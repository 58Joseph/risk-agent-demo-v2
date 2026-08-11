"""
风控数据分析 Agent - MySQL 数据层
创建10张风控业务表 + table_catalog元数据表(含join_keys) + Faker生成模拟数据
业务域: 交易/用户/风险/商户/设备/IP/黑名单/信贷/稽核/结算
"""
import os
import sys
import pymysql
from dotenv import load_dotenv
from faker import Faker
import random
from datetime import datetime, timedelta

load_dotenv()
fake = Faker("zh_CN")

# MySQL连接配置
MYSQL_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "localhost"),
    "port": int(os.getenv("MYSQL_PORT", 3306)),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", ""),
    "charset": "utf8mb4",
}
DATABASE_NAME = os.getenv("MYSQL_DATABASE", "risk_agent")


def get_connection(database=None):
    """获取MySQL连接"""
    config = MYSQL_CONFIG.copy()
    if database:
        config["database"] = database
    return pymysql.connect(**config)


def create_database():
    """创建数据库"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        f"CREATE DATABASE IF NOT EXISTS {DATABASE_NAME} "
        f"DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )
    conn.commit()
    conn.close()
    print(f"✅ 数据库 '{DATABASE_NAME}' 已创建/确认存在")


def init_tables():
    """创建10张风控业务表 + table_catalog元数据表(含join_keys)"""
    conn = get_connection(DATABASE_NAME)
    cursor = conn.cursor()

    # 先删除旧表（含table_catalog，因为结构变了）
    for tbl in ["merchant_settlements", "audit_logs", "loan_applications",
                "blacklist", "ip_records", "devices", "merchants",
                "risk_events", "transactions", "users", "table_catalog"]:
        cursor.execute(f"DROP TABLE IF EXISTS {tbl}")

    # 表1: users（用户画像）
    cursor.execute("""
    CREATE TABLE users (
        user_id VARCHAR(20) PRIMARY KEY,
        age INT,
        gender VARCHAR(10),
        credit_score INT,
        register_days INT,
        risk_level VARCHAR(10),
        INDEX idx_risk (risk_level),
        INDEX idx_credit (credit_score)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表2: transactions（交易记录）
    cursor.execute("""
    CREATE TABLE transactions (
        txn_id VARCHAR(20) PRIMARY KEY,
        user_id VARCHAR(20) NOT NULL,
        merchant_id VARCHAR(20),
        amount DECIMAL(12,2) NOT NULL,
        txn_time DATETIME NOT NULL,
        txn_type VARCHAR(20),
        is_fraud TINYINT DEFAULT 0,
        INDEX idx_user (user_id),
        INDEX idx_merchant (merchant_id),
        INDEX idx_time (txn_time),
        INDEX idx_fraud (is_fraud)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表3: risk_events（风险事件）
    cursor.execute("""
    CREATE TABLE risk_events (
        event_id VARCHAR(20) PRIMARY KEY,
        user_id VARCHAR(20) NOT NULL,
        event_type VARCHAR(30),
        risk_score DECIMAL(5,1),
        event_time DATETIME,
        status VARCHAR(20),
        INDEX idx_user (user_id),
        INDEX idx_type (event_type),
        INDEX idx_time (event_time)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表4: merchants（商户信息）
    cursor.execute("""
    CREATE TABLE merchants (
        merchant_id VARCHAR(20) PRIMARY KEY,
        merchant_name VARCHAR(100),
        industry VARCHAR(50),
        risk_rating VARCHAR(10),
        register_date DATE,
        INDEX idx_industry (industry),
        INDEX idx_rating (risk_rating)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表5: devices（设备指纹）
    cursor.execute("""
    CREATE TABLE devices (
        device_id VARCHAR(30) PRIMARY KEY,
        user_id VARCHAR(20) NOT NULL,
        device_type VARCHAR(20),
        os_version VARCHAR(30),
        is_rooted TINYINT DEFAULT 0,
        last_active DATETIME,
        INDEX idx_user (user_id),
        INDEX idx_rooted (is_rooted)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表6: ip_records（IP记录）
    cursor.execute("""
    CREATE TABLE ip_records (
        ip_id VARCHAR(20) PRIMARY KEY,
        user_id VARCHAR(20) NOT NULL,
        ip_address VARCHAR(45),
        region VARCHAR(50),
        is_proxy TINYINT DEFAULT 0,
        is_blacklisted TINYINT DEFAULT 0,
        login_time DATETIME,
        INDEX idx_user (user_id),
        INDEX idx_ip (ip_address),
        INDEX idx_proxy (is_proxy)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表7: blacklist（黑名单库）
    cursor.execute("""
    CREATE TABLE blacklist (
        blacklist_id VARCHAR(20) PRIMARY KEY,
        entity_id VARCHAR(20) NOT NULL,
        entity_type VARCHAR(20),
        reason VARCHAR(200),
        blocked_at DATETIME,
        INDEX idx_entity (entity_id),
        INDEX idx_type (entity_type)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表8: loan_applications（信贷申请）
    cursor.execute("""
    CREATE TABLE loan_applications (
        loan_id VARCHAR(20) PRIMARY KEY,
        user_id VARCHAR(20) NOT NULL,
        amount DECIMAL(12,2),
        term_months INT,
        status VARCHAR(20),
        apply_time DATETIME,
        approved_amount DECIMAL(12,2),
        INDEX idx_user (user_id),
        INDEX idx_status (status),
        INDEX idx_time (apply_time)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表9: audit_logs（稽核日志）
    cursor.execute("""
    CREATE TABLE audit_logs (
        log_id VARCHAR(20) PRIMARY KEY,
        operator VARCHAR(50),
        operation_type VARCHAR(30),
        target_table VARCHAR(50),
        target_id VARCHAR(20),
        operation_time DATETIME,
        result VARCHAR(20),
        INDEX idx_operator (operator),
        INDEX idx_type (operation_type),
        INDEX idx_time (operation_time)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 表10: merchant_settlements（商户结算）
    cursor.execute("""
    CREATE TABLE merchant_settlements (
        settlement_id VARCHAR(20) PRIMARY KEY,
        merchant_id VARCHAR(20) NOT NULL,
        settlement_amount DECIMAL(12,2),
        fee_amount DECIMAL(12,2),
        settlement_date DATE,
        status VARCHAR(20),
        INDEX idx_merchant (merchant_id),
        INDEX idx_date (settlement_date),
        INDEX idx_status (status)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    # 元数据表（新增 join_keys 字段，记录表间关联关系）
    cursor.execute("""
    CREATE TABLE table_catalog (
        table_name VARCHAR(50) PRIMARY KEY,
        business_domain VARCHAR(20),
        columns_desc TEXT,
        usage_example VARCHAR(200),
        keywords VARCHAR(200),
        join_keys TEXT
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    conn.commit()
    conn.close()
    print("✅ 11张表已创建: users, transactions, risk_events, merchants, devices, "
          "ip_records, blacklist, loan_applications, audit_logs, merchant_settlements, table_catalog")


def generate_users(n=500):
    """生成用户画像数据"""
    users = []
    risk_levels = ["低", "中", "高"]
    for i in range(n):
        users.append((
            f"U{i:06d}",
            random.randint(18, 70),
            random.choice(["男", "女"]),
            random.randint(300, 850),
            random.randint(1, 2000),
            random.choices(risk_levels, weights=[0.6, 0.3, 0.1])[0]
        ))
    return users


def generate_merchants(n=50):
    """生成商户信息数据"""
    merchants = []
    industries = ["餐饮", "零售", "电商", "出行", "娱乐", "教育", "医疗", "金融"]
    ratings = ["低风险", "中风险", "高风险"]
    for i in range(n):
        register_date = (datetime.now() - timedelta(days=random.randint(30, 1000))).date()
        merchants.append((
            f"M{i:04d}",
            f"{random.choice(['美团','京东','淘宝','拼多多','滴滴','星巴克','沃尔玛','海底捞'])}商户{i}",
            random.choice(industries),
            random.choices(ratings, weights=[0.7, 0.2, 0.1])[0],
            register_date
        ))
    return merchants


def generate_transactions(n=2000, users=None, merchants=None):
    """生成交易记录数据（关联user_id和merchant_id）"""
    txns = []
    txn_types = ["消费", "转账", "取现"]
    if users is None:
        users = generate_users()
    if merchants is None:
        merchants = generate_merchants()
    user_ids = [u[0] for u in users]
    merchant_ids = [m[0] for m in merchants]

    for i in range(n):
        txn_time = (datetime.now() - timedelta(days=random.randint(0, 90))).strftime("%Y-%m-%d %H:%M:%S")
        is_fraud = 1 if random.random() < 0.05 else 0  # 5%欺诈率
        txns.append((
            f"T{i:08d}",
            random.choice(user_ids),
            random.choice(merchant_ids),
            round(random.uniform(10, 10000), 2),
            txn_time,
            random.choice(txn_types),
            is_fraud
        ))
    return txns


def generate_risk_events(n=800, users=None):
    """生成风险事件数据"""
    events = []
    event_types = ["异地登录", "大额交易", "频繁交易", "异常行为", "账户盗用"]
    statuses = ["待处理", "已处理", "已忽略"]
    if users is None:
        users = generate_users()
    user_ids = [u[0] for u in users]

    for i in range(n):
        event_time = (datetime.now() - timedelta(days=random.randint(0, 60))).strftime("%Y-%m-%d %H:%M:%S")
        events.append((
            f"E{i:06d}",
            random.choice(user_ids),
            random.choice(event_types),
            round(random.uniform(0, 100), 1),
            event_time,
            random.choice(statuses)
        ))
    return events


def generate_devices(n=800, users=None):
    """生成设备指纹数据"""
    devices = []
    device_types = ["iOS", "Android", "Web", "PC"]
    if users is None:
        users = generate_users()
    user_ids = [u[0] for u in users]

    for i in range(n):
        last_active = (datetime.now() - timedelta(hours=random.randint(0, 720))).strftime("%Y-%m-%d %H:%M:%S")
        devices.append((
            f"D{i:06d}",
            random.choice(user_ids),
            random.choice(device_types),
            f"v{random.randint(10, 16)}.{random.randint(0, 5)}",
            1 if random.random() < 0.08 else 0,
            last_active
        ))
    return devices


def generate_ip_records(n=1000, users=None):
    """生成IP记录数据"""
    records = []
    regions = ["北京", "上海", "广州", "深圳", "杭州", "成都", "武汉", "南京", "境外"]
    if users is None:
        users = generate_users()
    user_ids = [u[0] for u in users]

    for i in range(n):
        login_time = (datetime.now() - timedelta(hours=random.randint(0, 1440))).strftime("%Y-%m-%d %H:%M:%S")
        records.append((
            f"IP{i:06d}",
            random.choice(user_ids),
            f"{random.randint(1,255)}.{random.randint(0,255)}.{random.randint(0,255)}.{random.randint(1,255)}",
            random.choice(regions),
            1 if random.random() < 0.05 else 0,
            1 if random.random() < 0.03 else 0,
            login_time
        ))
    return records


def generate_blacklist(n=100, users=None, merchants=None):
    """生成黑名单数据"""
    bl = []
    reasons = ["欺诈交易", "虚假身份", "套现", "洗钱嫌疑", "恶意退款", "设备异常"]
    if users is None:
        users = generate_users()
    if merchants is None:
        merchants = generate_merchants()

    for i in range(n):
        # 70%用户黑名单，30%商户黑名单
        if random.random() < 0.7:
            entity_id = random.choice([u[0] for u in users])
            entity_type = "user"
        else:
            entity_id = random.choice([m[0] for m in merchants])
            entity_type = "merchant"
        blocked_at = (datetime.now() - timedelta(days=random.randint(1, 365))).strftime("%Y-%m-%d %H:%M:%S")
        bl.append((
            f"B{i:05d}",
            entity_id,
            entity_type,
            random.choice(reasons),
            blocked_at
        ))
    return bl


def generate_loan_applications(n=600, users=None):
    """生成信贷申请数据"""
    loans = []
    statuses = ["审核中", "已通过", "已拒绝", "已放款", "已还款"]
    if users is None:
        users = generate_users()
    user_ids = [u[0] for u in users]

    for i in range(n):
        amount = round(random.uniform(5000, 500000), 2)
        status = random.choice(statuses)
        approved = amount if status in ["已放款", "已还款"] else 0
        apply_time = (datetime.now() - timedelta(days=random.randint(0, 180))).strftime("%Y-%m-%d %H:%M:%S")
        loans.append((
            f"L{i:06d}",
            random.choice(user_ids),
            amount,
            random.choice([3, 6, 12, 24, 36]),
            status,
            apply_time,
            approved
        ))
    return loans


def generate_audit_logs(n=500):
    """生成稽核日志数据"""
    logs = []
    operators = ["admin", "risk_officer", "audit_user", "system", "supervisor"]
    op_types = ["查询", "修改", "审批", "导出", "删除", "冻结"]
    tables = ["users", "transactions", "risk_events", "blacklist", "loan_applications"]
    results = ["成功", "成功", "成功", "失败"]

    for i in range(n):
        op_time = (datetime.now() - timedelta(hours=random.randint(0, 2000))).strftime("%Y-%m-%d %H:%M:%S")
        logs.append((
            f"AL{i:06d}",
            random.choice(operators),
            random.choice(op_types),
            random.choice(tables),
            f"REF{random.randint(0, 9999):06d}",
            op_time,
            random.choice(results)
        ))
    return logs


def generate_merchant_settlements(n=400, merchants=None):
    """生成商户结算数据"""
    settlements = []
    statuses = ["已结算", "处理中", "失败"]
    if merchants is None:
        merchants = generate_merchants()
    merchant_ids = [m[0] for m in merchants]

    for i in range(n):
        amount = round(random.uniform(1000, 100000), 2)
        fee = round(amount * random.uniform(0.003, 0.01), 2)
        sdate = (datetime.now() - timedelta(days=random.randint(0, 90))).date()
        settlements.append((
            f"S{i:06d}",
            random.choice(merchant_ids),
            amount,
            fee,
            sdate,
            random.choices(statuses, weights=[0.85, 0.1, 0.05])[0]
        ))
    return settlements


def insert_data():
    """插入所有模拟数据 + 元数据(含join_keys)"""
    create_database()
    init_tables()

    conn = get_connection(DATABASE_NAME)
    cursor = conn.cursor()

    # 生成数据
    print("正在生成模拟数据...")
    users = generate_users()
    merchants = generate_merchants()
    txns = generate_transactions(users=users, merchants=merchants)
    events = generate_risk_events(users=users)
    devices = generate_devices(users=users)
    ip_recs = generate_ip_records(users=users)
    blacklist = generate_blacklist(users=users, merchants=merchants)
    loans = generate_loan_applications(users=users)
    audit_logs = generate_audit_logs()
    settlements = generate_merchant_settlements(merchants=merchants)

    # 插入用户
    cursor.executemany(
        "INSERT INTO users (user_id, age, gender, credit_score, register_days, risk_level) "
        "VALUES (%s, %s, %s, %s, %s, %s)", users
    )

    # 插入商户
    cursor.executemany(
        "INSERT INTO merchants (merchant_id, merchant_name, industry, risk_rating, register_date) "
        "VALUES (%s, %s, %s, %s, %s)", merchants
    )

    # 插入交易
    cursor.executemany(
        "INSERT INTO transactions (txn_id, user_id, merchant_id, amount, txn_time, txn_type, is_fraud) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)", txns
    )

    # 插入风险事件
    cursor.executemany(
        "INSERT INTO risk_events (event_id, user_id, event_type, risk_score, event_time, status) "
        "VALUES (%s, %s, %s, %s, %s, %s)", events
    )

    # 插入设备指纹
    cursor.executemany(
        "INSERT INTO devices (device_id, user_id, device_type, os_version, is_rooted, last_active) "
        "VALUES (%s, %s, %s, %s, %s, %s)", devices
    )

    # 插入IP记录
    cursor.executemany(
        "INSERT INTO ip_records (ip_id, user_id, ip_address, region, is_proxy, is_blacklisted, login_time) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)", ip_recs
    )

    # 插入黑名单
    cursor.executemany(
        "INSERT INTO blacklist (blacklist_id, entity_id, entity_type, reason, blocked_at) "
        "VALUES (%s, %s, %s, %s, %s)", blacklist
    )

    # 插入信贷申请
    cursor.executemany(
        "INSERT INTO loan_applications (loan_id, user_id, amount, term_months, status, apply_time, approved_amount) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)", loans
    )

    # 插入稽核日志
    cursor.executemany(
        "INSERT INTO audit_logs (log_id, operator, operation_type, target_table, target_id, operation_time, result) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)", audit_logs
    )

    # 插入商户结算
    cursor.executemany(
        "INSERT INTO merchant_settlements (settlement_id, merchant_id, settlement_amount, fee_amount, settlement_date, status) "
        "VALUES (%s, %s, %s, %s, %s, %s)", settlements
    )

    # 插入table_catalog元数据（含join_keys，记录表间关联关系）
    catalog_data = [
        ("users", "用户",
         "user_id(用户ID), age(年龄), gender(性别), credit_score(信用分), register_days(注册天数), risk_level(风险等级)",
         "用户画像、风险评估、信用分析",
         "用户,画像,信用,风险,年龄,性别,注册",
         "user_id <- transactions.user_id, risk_events.user_id, devices.user_id, ip_records.user_id, loan_applications.user_id"),
        ("transactions", "交易",
         "txn_id(交易ID), user_id(用户ID), merchant_id(商户ID), amount(金额), txn_time(时间), txn_type(类型), is_fraud(是否欺诈)",
         "查询交易记录、统计欺诈、商户分析、交易趋势",
         "交易,欺诈,消费,转账,取现,金额,商户",
         "user_id -> users.user_id, merchant_id -> merchants.merchant_id"),
        ("risk_events", "风险",
         "event_id(事件ID), user_id(用户ID), event_type(类型), risk_score(评分), event_time(时间), status(状态)",
         "风险事件监控、事件统计、状态跟踪",
         "风险,事件,异常,异地登录,大额,频繁,盗用",
         "user_id -> users.user_id"),
        ("merchants", "商户",
         "merchant_id(商户ID), merchant_name(商户名称), industry(行业), risk_rating(风险评级), register_date(注册日期)",
         "商户风险评估、行业分析、商户交易统计",
         "商户,行业,评级,结算,费率",
         "merchant_id <- transactions.merchant_id, merchant_settlements.merchant_id, blacklist.entity_id"),
        ("devices", "设备",
         "device_id(设备ID), user_id(用户ID), device_type(设备类型), os_version(系统版本), is_rooted(是否root), last_active(最后活跃)",
         "设备指纹分析、异常设备检测、多账号关联",
         "设备,指纹,root,越狱,模拟器,多账号",
         "user_id -> users.user_id"),
        ("ip_records", "IP",
         "ip_id(IP记录ID), user_id(用户ID), ip_address(IP地址), region(地域), is_proxy(是否代理), is_blacklisted(是否黑名单IP), login_time(登录时间)",
         "IP风险分析、异地登录检测、代理检测",
         "IP,地址,地域,代理,黑名单,登录,异地",
         "user_id -> users.user_id"),
        ("blacklist", "黑名单",
         "blacklist_id(黑名单ID), entity_id(实体ID), entity_type(实体类型user/merchant), reason(原因), blocked_at(拉黑时间)",
         "黑名单查询、风险拦截、实体风险评估",
         "黑名单,拉黑,拦截,封禁,欺诈,套现",
         "entity_id -> users.user_id (when entity_type=user), entity_id -> merchants.merchant_id (when entity_type=merchant)"),
        ("loan_applications", "信贷",
         "loan_id(申请ID), user_id(用户ID), amount(申请金额), term_months(期限月数), status(状态), apply_time(申请时间), approved_amount(批准金额)",
         "信贷申请分析、审批通过率、额度统计",
         "信贷,贷款,申请,审批,额度,期限,放款",
         "user_id -> users.user_id"),
        ("audit_logs", "稽核",
         "log_id(日志ID), operator(操作人), operation_type(操作类型), target_table(目标表), target_id(目标ID), operation_time(操作时间), result(结果)",
         "稽核审计、操作追溯、合规检查",
         "稽核,审计,日志,操作,合规,追溯",
         "target_id -> 对应target_table的主键"),
        ("merchant_settlements", "结算",
         "settlement_id(结算ID), merchant_id(商户ID), settlement_amount(结算金额), fee_amount(手续费), settlement_date(结算日期), status(状态)",
         "商户结算分析、手续费统计、资金流水",
         "结算,手续费,流水,对账,商户资金",
         "merchant_id -> merchants.merchant_id"),
    ]
    cursor.executemany(
        "INSERT INTO table_catalog (table_name, business_domain, columns_desc, usage_example, keywords, join_keys) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        catalog_data
    )

    conn.commit()

    # 验证数据量
    tables_info = [
        ("users", "用户"), ("transactions", "交易"), ("risk_events", "风险事件"),
        ("merchants", "商户"), ("devices", "设备"), ("ip_records", "IP记录"),
        ("blacklist", "黑名单"), ("loan_applications", "信贷申请"),
        ("audit_logs", "稽核日志"), ("merchant_settlements", "商户结算"),
    ]
    print(f"\n✅ 数据插入完成:")
    for tbl, label in tables_info:
        cursor.execute(f"SELECT COUNT(*) FROM {tbl}")
        cnt = cursor.fetchone()[0]
        print(f"   {label}表({tbl}): {cnt} 条")

    cursor.execute("SELECT COUNT(*) FROM transactions WHERE is_fraud=1")
    fraud_count = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM table_catalog")
    catalog_count = cursor.fetchone()[0]
    print(f"   其中欺诈交易: {fraud_count} 条")
    print(f"   元数据表: {catalog_count} 条")

    conn.close()


if __name__ == "__main__":
    # 验证MySQL连接
    password = MYSQL_CONFIG["password"]
    if not password or "在这里填入" in password:
        print("❌ MYSQL_PASSWORD 未配置，请检查 .env 文件")
        sys.exit(1)

    print(f"🔗 连接 MySQL {MYSQL_CONFIG['host']}:{MYSQL_CONFIG['port']} (user={MYSQL_CONFIG['user']})...")
    print(f"📊 生成数据到数据库: {DATABASE_NAME}")
    print()

    insert_data()
    print()
    print("🎉 MySQL 数据层初始化完成！")
