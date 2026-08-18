"""Static domain catalog: taxonomy, products, carriers, routing groups, KB coverage."""

# --- category taxonomy (FR-1) ---
TAXONOMY = {
    "billing": ["double_charge", "wrong_amount", "refund_status", "invoice_needed", "subscription_cancel"],
    "technical": ["login_issue", "app_crash", "device_not_working", "order_site_error", "password_reset"],
    "delivery": ["where_is_order", "delivery_delay", "damaged_package", "change_address",
                 "marked_delivered_not_received"],
    "return": ["how_to_return", "refund_after_return", "exchange_item", "warranty_claim"],
    "other": ["partnership", "vacancy", "praise", "loyalty_balance", "unclear"],
}

SUBCAT_WEIGHTS = {
    "billing": {"double_charge": 0.22, "wrong_amount": 0.18, "refund_status": 0.30,
                "invoice_needed": 0.14, "subscription_cancel": 0.16},
    "technical": {"login_issue": 0.26, "app_crash": 0.18, "device_not_working": 0.28,
                  "order_site_error": 0.12, "password_reset": 0.16},
    "delivery": {"where_is_order": 0.34, "delivery_delay": 0.28, "damaged_package": 0.14,
                 "change_address": 0.14, "marked_delivered_not_received": 0.10},
    "return": {"how_to_return": 0.34, "refund_after_return": 0.30, "exchange_item": 0.16,
               "warranty_claim": 0.20},
    "other": {"partnership": 0.18, "vacancy": 0.10, "praise": 0.22, "loyalty_balance": 0.22,
              "unclear": 0.28},
}

# subcats whose story is tied to a specific order
ORDER_SUBCATS = {
    "double_charge", "wrong_amount", "refund_status", "invoice_needed",
    "where_is_order", "delivery_delay", "damaged_package", "change_address",
    "marked_delivered_not_received", "how_to_return", "refund_after_return",
    "exchange_item", "warranty_claim", "device_not_working",
}

# urgency floor P2 regardless of signals (see cost matrix, section 1.5)
URGENT_SUBCATS = {"damaged_package", "marked_delivered_not_received", "double_charge", "warranty_claim"}

# --- routing groups (FR-4) ---
GROUPS = {"billing": "L1-Billing", "technical": "L1-Tech", "delivery": "L1-Logistics",
          "return": "L1-Returns", "other": "L1-General"}
ALL_GROUPS = list(GROUPS.values())

GROUP_ROSTER = {
    "L1-Billing": ["OP-01", "OP-02", "OP-03"],
    "L1-Tech": ["OP-04", "OP-05", "OP-06"],
    "L1-Logistics": ["OP-07", "OP-08", "OP-09"],
    "L1-Returns": ["OP-10", "OP-11"],
    "L1-General": ["OP-12"],
}
EXP_OPERATORS = {"OP-02", "OP-05", "OP-08", "OP-11"}
CTRL_OPERATORS = {"OP-03", "OP-06", "OP-09", "OP-10"}

OPERATOR_NAMES = {
    "OP-01": "Olivia Dane", "OP-02": "Marta Green", "OP-03": "Elias Cole",
    "OP-04": "Steven Kane", "OP-05": "Jane Solway", "OP-06": "Brandon Pace",
    "OP-07": "Irene Hayes", "OP-08": "Oscar Trent", "OP-09": "Dara Grant",
    "OP-10": "Victor Sorrel", "OP-11": "Sofia Vernon", "OP-12": "Jamie Little",
}

# --- refusal rubric (FR-6) ---
REFUSE_SUBCATS = {
    "partnership": "no_kb_article",
    "vacancy": "no_kb_article",
    "loyalty_balance": "missing_data_access",
    "unclear": "ambiguous_request",
}

# secondary topics used to build two-topic (ambiguous) tickets
SECONDARY_POOL = ["invoice_needed", "refund_status", "exchange_item",
                  "subscription_cancel", "where_is_order", "how_to_return"]
SUBCAT_TO_CAT = {s: c for c, subs in TAXONOMY.items() for s in subs}

# --- products (fictional brand names on purpose), prices in USD ---
# (sku, name, price_usd, warranty_months)
PRODUCTS = [
    ("SKU-1001", "AuraPhone X2 smartphone", 379, 24),
    ("SKU-1002", "AuraPhone X2 Lite smartphone", 249, 24),
    ("SKU-1003", "NovaTab 11 tablet", 319, 24),
    ("SKU-1004", "Vertex 15 laptop", 749, 24),
    ("SKU-1005", "EchoBeat Mini earbuds", 49, 12),
    ("SKU-1006", "EchoBeat Pro headphones", 89, 12),
    ("SKU-1007", "BoomCube 30 speaker", 65, 12),
    ("SKU-1008", "DustBot S5 robot vacuum", 299, 24),
    ("SKU-1009", "StormVac 600 vacuum cleaner", 109, 24),
    ("SKU-1010", "BrewMate 200 coffee machine", 139, 12),
    ("SKU-1011", "HeatFlow 1.7 kettle", 25, 12),
    ("SKU-1012", "CookPro 5L multicooker", 79, 12),
    ("SKU-1013", "LinkWave AX1500 router", 59, 24),
    ("SKU-1014", "VoltGo 20000 power bank", 35, 12),
    ("SKU-1015", "VoltGo 65W charger", 22, 12),
    ("SKU-1016", "PulseFit 4 smartwatch", 129, 12),
    ("SKU-1017", "PulseFit Band fitness tracker", 39, 12),
    ("SKU-1018", "VisionMax 43 TV", 399, 24),
    ("SKU-1019", "ClearView 27 monitor", 219, 24),
    ("SKU-1020", "TypeMaster TKL keyboard", 69, 12),
    ("SKU-1021", "SwiftPoint Pro mouse", 42, 12),
    ("SKU-1022", "StreamEye HD webcam", 49, 12),
    ("SKU-1023", "GlideSteam 2400 iron", 29, 12),
    ("SKU-1024", "AirStyle 2000 hair dryer", 36, 12),
    ("SKU-1025", "TechNova Plus subscription (mo.)", 5, 0),
]
PRODUCT_BY_SKU = {p[0]: p for p in PRODUCTS}

CARRIERS = {"SwiftPost": 0.7, "PostLine": 0.2, "CourierGo": 0.1}

PURCHASE_CHANNELS = {"site": 0.55, "app": 0.30, "marketplace": 0.10, "phone": 0.05}
CHANNEL_TEXT = {
    "site": "on the website",
    "app": "via the app",
    "marketplace": "on a marketplace",
    "phone": "by phone",
}

PAYMENTS = {"credit card": 0.45, "Apple Pay": 0.18, "Google Pay": 0.12,
            "cash on delivery": 0.17, "installments": 0.08}

ORDER_STATUSES = {"delivered": 0.72, "in_transit": 0.10, "processing": 0.08,
                  "returned": 0.06, "cancelled": 0.04}

DEVICES = ["iPhone 13", "iPhone 15", "Samsung Galaxy A54", "Samsung Galaxy S23",
           "Xiaomi Redmi Note 12", "Google Pixel 8", "Motorola G84"]

# KB coverage: subcat -> active article ids. Filled to match datagen/kb.py.
KB_COVERAGE = {
    "how_to_return": ["KB-001"],
    "refund_after_return": ["KB-002"],
    "double_charge": ["KB-004"],
    "wrong_amount": ["KB-005"],
    "refund_status": ["KB-006"],
    "invoice_needed": ["KB-007"],
    "subscription_cancel": ["KB-008"],
    "where_is_order": ["KB-010"],
    "delivery_delay": ["KB-011"],
    "damaged_package": ["KB-013"],
    "change_address": ["KB-014"],
    "marked_delivered_not_received": ["KB-015"],
    "login_issue": ["KB-016"],
    "password_reset": ["KB-017"],
    "app_crash": ["KB-018"],
    "device_not_working": ["KB-019"],
    "warranty_claim": ["KB-020"],
    "exchange_item": ["KB-021"],
    "order_site_error": ["KB-022"],
    "praise": ["KB-023"],
}
# outdated-but-still-active articles that contradict the fresh ones (risk 1.8)
OUTDATED_FOR = {"refund_after_return": "KB-003", "subscription_cancel": "KB-009",
                "delivery_delay": "KB-012"}
