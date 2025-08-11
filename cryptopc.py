import hashlib
import json
import time
from flask import Flask, request, jsonify, render_template_string
import requests
import random
from ecdsa import SigningKey, SECP256k1
import threading

def hash_string(data_string):
    sha = hashlib.sha256()
    sha.update(data_string.encode('utf-8'))
    return sha.hexdigest()

class Block:
    def __init__(self, index, transactions, previous_hash, nonce=0, **kwargs):
        self.index = index
        self.transactions = transactions
        self.previous_hash = previous_hash
        self.timestamp = time.time()
        self.nonce = nonce
        if 'hash' in kwargs:
            self.hash = kwargs['hash']
        else:
            self.hash = self.calculate_hash()

    def calculate_hash(self):
        block_string = json.dumps({
            "index": self.index,
            "transactions": self.transactions,
            "previous_hash": self.previous_hash,
            "timestamp": self.timestamp,
            "nonce": self.nonce
        }, sort_keys=True)
        return hash_string(block_string)

app = Flask(__name__)

PEERS = set()
BLOCKCHAIN = []
PENDING_TRANSACTIONS = []
NODE_ADDRESS = ""
BOOTSTRAP_NODE = "http://127.0.0.1:5000"

PRIVATE_KEY = None
PUBLIC_KEY = None
WALLET_ADDRESS = None
LAST_MINED_TIME = 0
LAST_MINED_Timer = 20
new_hashstartswith = "z"

def generate_wallet():
    global PRIVATE_KEY, PUBLIC_KEY, WALLET_ADDRESS
    if WALLET_ADDRESS:
        return
        
    private_key_obj = SigningKey.generate(curve=SECP256k1)
    PRIVATE_KEY = private_key_obj.to_string().hex()
    public_key_obj = private_key_obj.get_verifying_key()
    PUBLIC_KEY = public_key_obj.to_string().hex()
    WALLET_ADDRESS = hashlib.sha256(PUBLIC_KEY.encode()).hexdigest()
    print(f"تم إنشاء محفظة جديدة. عنوان المحفظة: {WALLET_ADDRESS}")

def create_genesis_block():
    global BLOCKCHAIN
    if not BLOCKCHAIN:
        generate_wallet()
        genesis_transactions = [
            {"from": "Genesis", "to": WALLET_ADDRESS, "amount": 100, "fee": 0}
        ]
        genesis_block = Block(0, genesis_transactions, "0")
        BLOCKCHAIN.append(genesis_block)
        print("تم إنشاء الكتلة الأولى (Genesis Block) بنجاح.")

def get_balance(address):
    balance = 0
    for block in BLOCKCHAIN:
        for tx in block.transactions:
            if tx.get("to") == address:
                balance += tx.get("amount")
            if tx.get("from") == address:
                balance -= tx.get("amount") + tx.get("fee", 0)
    for tx in PENDING_TRANSACTIONS:
        if tx.get("to") == address:
            balance += tx.get("amount")
        if tx.get("from") == address:
            balance -= tx.get("amount") + tx.get("fee", 0)
    return balance

@app.route('/')
def index():
    node_peers = list(PEERS)
    chain_info = {
        "length": len(BLOCKCHAIN),
        "last_block": BLOCKCHAIN[-1].__dict__ if BLOCKCHAIN else None
    }
    balance = get_balance(WALLET_ADDRESS)
    return render_template_string(HTML_TEMPLATE, peers=node_peers, chain_info=chain_info, wallet_address=WALLET_ADDRESS, balance=balance, pending_txs=PENDING_TRANSACTIONS)

@app.route('/get_status', methods=['GET'])
def get_status():
    global LAST_MINED_TIME
    time_left = 0
    if time.time() - LAST_MINED_TIME < LAST_MINED_Timer and LAST_MINED_TIME != 0:
        time_left = int(LAST_MINED_Timer - (time.time() - LAST_MINED_TIME))

    response = {
        "wallet_address": WALLET_ADDRESS,
        "balance": get_balance(WALLET_ADDRESS),
        "peers": list(PEERS),
        "pending_txs": PENDING_TRANSACTIONS,
        "chain_info": {
            "length": len(BLOCKCHAIN),
            "last_block": BLOCKCHAIN[-1].__dict__ if BLOCKCHAIN else None
        },
        "time_left": time_left
    }
    return jsonify(response), 200

@app.route('/new_transaction', methods=['POST'])
def new_transaction():
    tx_data = request.get_json()
    required = ["to", "amount"]
    if not all(k in tx_data for k in required):
        return jsonify({"message": "بيانات المعاملة غير كاملة."}), 400

    tx_data["from"] = WALLET_ADDRESS
    tx_data["fee"] = 0.1
    
    if get_balance(WALLET_ADDRESS) < tx_data["amount"] + tx_data["fee"]:
        return jsonify({"message": "رصيد غير كافٍ للتحويل."}), 400
    
    global PENDING_TRANSACTIONS
    PENDING_TRANSACTIONS.append(tx_data)
    broadcast_pending_transactions()
    
    return jsonify({"message": "تمت إضافة المعاملة بنجاح. في انتظار التعدين."}), 201

@app.route('/pending_transactions', methods=['POST'])
def receive_pending_transactions():
    global PENDING_TRANSACTIONS
    transactions = request.get_json().get('transactions')
    if not transactions:
        return jsonify({"message": "لا توجد معاملات لإضافتها."}), 400
    
    for tx in transactions:
        PENDING_TRANSACTIONS.append(tx)
    
    return jsonify({"message": f"تم استلام {len(transactions)} معاملة جديدة."}), 200

def broadcast_pending_transactions():
    for peer in list(PEERS):
        try:
            requests.post(f"{peer}/pending_transactions", json={"transactions": PENDING_TRANSACTIONS})
        except requests.exceptions.ConnectionError as e:
            print(f"فشل النشر لـ {peer}: {e}. إزالة العُقدة من القائمة.")
            PEERS.discard(peer)

@app.route('/mine', methods=['POST'])
def mine_and_broadcast():
    global PENDING_TRANSACTIONS, LAST_MINED_TIME
    
    if time.time() - LAST_MINED_TIME < LAST_MINED_Timer and LAST_MINED_TIME != 0:
        time_left = int(LAST_MINED_Timer - (time.time() - LAST_MINED_TIME))
        minutes = time_left // 60
        seconds = time_left % 60
        return jsonify({"message": f"يجب الانتظار للتعدين. الوقت المتبقي: {minutes} دقيقة و {seconds} ثانية."}), 400

    if not BLOCKCHAIN:
        return jsonify({"message": "لا يمكن التعدين. السلسلة فارغة."}), 400
        
    mining_reward = random.randint(1, 10)
    new_transactions = [{"from": "Mining Reward", "to": WALLET_ADDRESS, "amount": mining_reward, "fee": 0}]
    
    new_transactions.extend(PENDING_TRANSACTIONS)
    
    last_block = BLOCKCHAIN[-1]
    new_block = Block(last_block.index + 1, new_transactions, last_block.hash)
    
    print("بدء التعدين التلقائي...")
    nonce = 0
    while True:
        new_block.nonce = nonce
        new_hash = new_block.calculate_hash()
        if new_hash.startswith(new_hashstartswith): 
            new_block.hash = new_hash
            print(f"تم إيجاد nonce: {nonce} والهاش: {new_hash}")
            break
        nonce += 1
    
    BLOCKCHAIN.append(new_block)
    PENDING_TRANSACTIONS = []
    LAST_MINED_TIME = time.time()
    
    broadcast_block(new_block)
    
    return jsonify({
        "message": f"تم التعدين بنجاح! حصلت على مكافأة {mining_reward}.",
        "nonce_count": nonce
    }), 201

def broadcast_block(new_block):
    print("نشر الكتلة لكل العُقد الموصولة.")
    for peer in list(PEERS):
        try:
            requests.post(f"{peer}/add_block", json=new_block.__dict__)
        except requests.exceptions.ConnectionError as e:
            print(f"فشل النشر لـ {peer}: {e}. إزالة العُقدة من القائمة.")
            PEERS.discard(peer)

@app.route('/add_block', methods=['POST'])
def add_block_endpoint():
    new_block_data = request.get_json()
    if new_block_data.get('previous_hash') != BLOCKCHAIN[-1].hash:
        print("فشل إضافة الكتلة. الهاش السابق غير صحيح. يتم حل التعارض...")
        threading.Thread(target=resolve_conflicts).start()
        return jsonify({"message": "فشل إضافة الكتلة. يتم حل التعارض."}), 400

    new_block = Block(
        new_block_data['index'],
        new_block_data['transactions'],
        new_block_data['previous_hash']
    )
    
    BLOCKCHAIN.append(new_block)
    global PENDING_TRANSACTIONS
    for tx in new_block_data['transactions']:
        if tx in PENDING_TRANSACTIONS:
            PENDING_TRANSACTIONS.remove(tx)
    print(f"تم إضافة كتلة جديدة بنجاح. رقم الكتلة: {new_block.index}")
    return jsonify({"message": "تم إضافة الكتلة بنجاح."}), 200

def resolve_conflicts():
    global BLOCKCHAIN
    
    longest_chain = None
    max_length = len(BLOCKCHAIN)
    
    print("بدء حل تعارض السلاسل.")
    
    for peer in list(PEERS):
        try:
            response = requests.get(f"{peer}/get_blockchain")
            if response.status_code == 200:
                data = response.json()
                chain = [Block(**b) for b in data.get('blockchain')]
                
                if len(chain) > max_length:
                    max_length = len(chain)
                    longest_chain = chain
        except requests.exceptions.ConnectionError as e:
            print(f"فشل الاتصال بـ {peer}: {e}. إزالة العُقدة من القائمة.")
            PEERS.discard(peer)
            
    if longest_chain:
        BLOCKCHAIN = longest_chain
        print("تم استبدال السلسلة المحلية بالسلسلة الأطول.")
    else:
        print("السلسلة المحلية هي الأطول أو لا توجد سلسلة أطول متاحة.")

@app.route('/get_blockchain', methods=['GET'])
def get_blockchain_endpoint():
    response = {
        'blockchain': [block.__dict__ for block in BLOCKCHAIN]
    }
    return jsonify(response), 200

@app.route('/register_node', methods=['POST'])
def register_node():
    node_address = request.get_json().get('address')
    if not node_address:
        return "عنوان العُقدة مطلوب.", 400
    
    PEERS.add(node_address)
    
    peers_to_send = list(PEERS)
    peers_to_send.append(NODE_ADDRESS)
    
    response = {
        'message': 'تم التسجيل بنجاح. قائمة العُقد والسلسلة الحالية.',
        'blockchain': [block.__dict__ for block in BLOCKCHAIN],
        'peers': peers_to_send
    }
    return jsonify(response), 201

def join_network():
    print("محاولة الانضمام للشبكة...")
    global NODE_ADDRESS, LAST_MINED_TIME

    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.255.255.255', 1))
        NODE_ADDRESS = f"http://{s.getsockname()[0]}:5000"
    except Exception:
        NODE_ADDRESS = "http://127.0.0.1:5000"
    finally:
        s.close()
    
    print(f"عنوان العُقدة الحالي: {NODE_ADDRESS}")
    generate_wallet()

    try:
        if BOOTSTRAP_NODE != NODE_ADDRESS:
            response = requests.post(
                f"{BOOTSTRAP_NODE}/register_node",
                json={"address": NODE_ADDRESS}
            )
            if response.status_code == 201:
                data = response.json()
                global BLOCKCHAIN, PEERS
                
                received_chain = [Block(**b) for b in data.get('blockchain')]
                if len(received_chain) > len(BLOCKCHAIN):
                    BLOCKCHAIN = received_chain
                    LAST_MINED_TIME = BLOCKCHAIN[-1].timestamp
                    print("تم مزامنة السلسلة بنجاح.")
                
                received_peers = set(data.get('peers'))
                PEERS.update(received_peers)
                PEERS.discard(NODE_ADDRESS)
                print("تم مزامنة قائمة العُقد بنجاح.")

                broadcast_self_address()

            else:
                print(f"فشل الانضمام للشبكة: {response.text}")
        else:
            print("هذه العُقدة هي عُقدة البداية.")
            create_genesis_block()
            LAST_MINED_TIME = time.time()
    except requests.exceptions.ConnectionError:
        print("فشل الاتصال بعُقدة البداية. بدء الشبكة كأول عُقدة.")
        create_genesis_block()
        LAST_MINED_TIME = time.time()

def broadcast_self_address():
    for peer in list(PEERS):
        try:
            requests.post(f"{peer}/register_node", json={"address": NODE_ADDRESS})
        except requests.exceptions.ConnectionError as e:
            print(f"فشل الإبلاغ عن عنوان العقدة لـ {peer}: {e}. إزالة العُقدة.")
            PEERS.discard(peer)
        
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>محاكاة البلوك تشين</title>
    <style>
        body {
            font-family: Arial, sans-serif;
            margin: 0;
            background-color: #f4f4f4;
            display: flex;
            height: 100vh;
            overflow: hidden;
            color: #333;
        }
        .container {
            display: flex;
            flex-direction: column;
            flex-grow: 1;
            padding: 20px;
            gap: 20px;
            box-sizing: border-box;
        }
        .peers-sidebar {
            background: #2c3e50;
            color: white;
            padding: 20px;
            width: 250px;
            height: 100vh;
            box-sizing: border-box;
            overflow-y: auto;
        }
        .peers-sidebar h3 {
            margin-top: 0;
            border-bottom: 2px solid white;
            padding-bottom: 10px;
        }
        .peers-sidebar ul {
            list-style: none;
            padding: 0;
        }
        .peers-sidebar li {
            background: #34495e;
            margin-bottom: 5px;
            padding: 10px;
            border-radius: 3px;
            word-wrap: break-word;
        }
        .row {
            display: flex;
            gap: 20px;
            flex-grow: 1;
        }
        .info-box {
            background: white;
            padding: 20px;
            border-radius: 8px;
            box-shadow: 0 0 10px rgba(0,0,0,0.1);
            flex: 1;
            display: flex;
            flex-direction: column;
        }
        h1, h2 { text-align: center; color: #333; }
        .info-box h3 { margin-top: 0; }
        .info-box ul { list-style: none; padding: 0; }
        .info-box li { background: #eee; margin-bottom: 5px; padding: 10px; border-radius: 3px; }
        .transfer-section, .mine-section { text-align: center; }
        button, input[type="text"] {
            padding: 10px;
            font-size: 16px;
            border-radius: 5px;
            border: 1px solid #ccc;
            width: 100%;
            margin-bottom: 10px;
            box-sizing: border-box;
        }
        button {
            background-color: #4CAF50;
            color: white;
            border: none;
            cursor: pointer;
            margin-top: 10px;
        }
        button:hover { background-color: #45a049; }
        #message, #transfer_message { margin-top: 10px; font-weight: bold; }
        pre {
            background-color: #333;
            color: white;
            padding: 10px;
            border-radius: 5px;
            overflow-x: auto;
            flex-grow: 1;
            white-space: pre-wrap;
            word-wrap: break-word;
        }
        #mine-button[disabled] {
            background-color: #ccc;
            cursor: not-allowed;
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>محاكاة شبكة البلوك تشين</h1>
        <div class="row">
            <div class="info-box" style="flex: 3;">
                <h3>معلومات المحفظة</h3>
                <p><strong>عنوان المحفظة:</strong> <span id="wallet_address">{{ wallet_address }}</span></p>
                <p><strong>رصيد المحفظة:</strong> <span id="wallet_balance">{{ balance }}</span> عملة</p>
            </div>
            <div class="info-box" style="flex: 3;">
                <div class="transfer-section">
                    <h2>إرسال عملات</h2>
                    <input type="text" id="recipient_address" placeholder="عنوان المحفظة المستلمة">
                    <input type="text" id="amount" placeholder="المبلغ">
                    <button onclick="sendTransaction()">إرسال</button>
                    <div id="transfer_message"></div>
                </div>
            </div>
        </div>
        <div class="row">
            <div class="info-box" style="flex: 3;">
                <div class="mine-section">
                    <h2>إضافة كتلة جديدة (التعدين)</h2>
                    <div id="challenge"></div>
                    <button id="mine-button" onclick="mineBlock()">ابدأ التعدين</button>
                    <div id="message"></div>
                </div>
            </div>
            <div class="info-box" style="flex: 3;">
                <h3>معلومات السلسلة (Blockchain)</h3>
                <p><strong>طول السلسلة:</strong> <span id="chain_length">{{ chain_info.length }}</span></p>
                <p><strong>هاش آخر كتلة:</strong> <br><span id="last_block_hash">{{ chain_info.last_block.hash if chain_info.last_block else 'لا توجد كتل بعد.' }}</span></p>
                <p><strong>بيانات آخر كتلة:</strong> <br><pre id="last_block_txs">{{ chain_info.last_block.transactions if chain_info.last_block else 'لا توجد كتل بعد.' }}</pre></p>
            </div>
        </div>
    </div>
    <div class="peers-sidebar">
        <h3>العُقد الأخرى (Peers)</h3>
        <ul id="peers_list">
            {% for peer in peers %}
            <li>{{ peer }}</li>
            {% else %}
            <li>لا توجد عُقد أخرى متصلة.</li>
            {% endfor %}
        </ul>
        <br>
        <h3>المعاملات المعلقة (<span id="pending_txs_count">{{ pending_txs|length }}</span>)</h3>
        <ul id="pending_txs_list">
            {% for tx in pending_txs %}
            <li>من: {{ tx.from }} إلى: {{ tx.to }}، المبلغ: {{ tx.amount }}</li>
            {% else %}
            <li>لا توجد معاملات معلقة حاليًا.</li>
            {% endfor %}
        </ul>
    </div>
    <script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
    <script>
        function mineBlock() {
            // إيقاف الزر أول ما المستخدم يضغط عليه
            $('#mine-button').prop('disabled', true);
            $('#message').text('جارٍ التعدين، يرجى الانتظار...');

            $.ajax({
                url: '/mine',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({}),
                success: function(data) {
                    $('#message').html(data.message + '<br>' + 'عدد محاولات الهاشينج: ' + data.nonce_count);
                },
                error: function(xhr, status, error) {
                    const response = JSON.parse(xhr.responseText);
                    $('#message').text('خطأ: ' + response.message);
                },
                complete: function() {
                    // الزر هيتم تفعيله من خلال دالة updateData()
                }
            });
        }
        
        function sendTransaction() {
            const recipient_address = $('#recipient_address').val();
            const amount = parseFloat($('#amount').val());
            
            if (!recipient_address || isNaN(amount) || amount <= 0) {
                alert('الرجاء إدخال عنوان ومبلغ صحيحين.');
                return;
            }
            
            const payload = {
                to: recipient_address,
                amount: amount
            };
            
            $.ajax({
                url: '/new_transaction',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(payload),
                success: function(data) {
                    $('#transfer_message').text(data.message);
                },
                error: function(xhr, status, error) {
                    const response = JSON.parse(xhr.responseText);
                    $('#transfer_message').text('خطأ: ' + response.message);
                }
            });
        }

        function updateData() {
            $.get('/get_status', function(data) {
                $('#wallet_address').text(data.wallet_address);
                $('#wallet_balance').text(data.balance);
                const peersList = data.peers.map(peer => `<li>${peer}</li>`).join('');
                $('#peers_list').html(peersList || '<li>لا توجد عُقد أخرى متصلة.</li>');
                const pendingTxsList = data.pending_txs.map(tx => 
                    `<li>من: ${tx.from} إلى: ${tx.to}، المبلغ: ${tx.amount}</li>`).join('');
                $('#pending_txs_count').text(data.pending_txs.length);
                $('#pending_txs_list').html(pendingTxsList || '<li>لا توجد معاملات معلقة حاليًا.</li>');
                $('#chain_length').text(data.chain_info.length);
                if (data.chain_info.last_block) {
                    $('#last_block_hash').text(data.chain_info.last_block.hash);
                    $('#last_block_txs').text(JSON.stringify(data.chain_info.last_block.transactions, null, 2));
                } else {
                    $('#last_block_hash').text('لا توجد كتل بعد.');
                    $('#last_block_txs').text('لا توجد كتل بعد.');
                }
                
                // --- المنطق الجديد لتفعيل وإيقاف الزر ---
                if (data.time_left > 0) {
                    let minutes = Math.floor(data.time_left / 60);
                    let seconds = data.time_left % 60;
                    $('#mine-button').prop('disabled', true);
                    $('#challenge').text('يجب الانتظار بين التعدين. الوقت المتبقي: ' + minutes + ' دقيقة و ' + seconds + ' ثانية.');
                } else {
                    $('#mine-button').prop('disabled', false);
                    $('#challenge').text('يمكنك الآن بدء التعدين.');
                }
            });
        }

        $(document).ready(function() {
            setInterval(updateData, 1000); // تحديث كل ثانية لإظهار المؤقت
        });
    </script>
</body>
</html>
"""


if __name__ == '__main__':
    join_network()
    app.run(host='0.0.0.0', port=5000)