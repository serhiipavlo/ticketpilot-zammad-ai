"""Knowledge base generator.

The KB is constructed by hand for this synthetic domain (per brief section 1.9 the
public dialogue datasets ship no KB, so we build our own). Three articles are
deliberately stale-but-still-active and contradict fresh ones (KB-003 vs KB-002,
KB-009 vs KB-008, KB-012 vs KB-011) to reproduce risk 1.8 "knowledge base is stale
and contradictory". The truth about staleness lives only in the hidden `_sim` field.
"""

_A = [
    # (kb_id, subcat, title, body, updated_at, sim)
    ("KB-001", "how_to_return", "Returning items in original condition",
     "Items in original condition can be returned within 14 days of purchase under consumer protection law. Conditions: full packaging, no signs of use. Procedure: account → Orders → \"Return\" → pick a reason → print the shipping label. Return shipping is paid by the customer, except for manufacturing defects. The refund goes to the payment card after the warehouse accepts the item.",
     "2026-02-11", None),
    ("KB-002", "refund_after_return", "Refund timing after a return",
     "Once a return reaches the warehouse, the item passes a completeness check (up to 1 business day). The refund is then issued to the payment card within 5–7 business days. For cash-on-delivery orders the refund goes by bank transfer to the account the customer provides in the request. If the deadline is exceeded, the agent opens a finance request flagged \"overdue refund\".",
     "2026-01-28", None),
    ("KB-003", "refund_after_return", "Refunds for returned items",
     "Refunds for returned items are issued within 14 business days after the warehouse receives the item. To speed things up the customer can provide the dispatch receipt. Refunds are possible only to the same card that was used for payment.",
     "2023-06-02", {"outdated": True, "contradicts": "KB-002"}),
    ("KB-004", "double_charge", "Double charge on card payments",
     "Step 1: distinguish a pending hold from a settled charge — in the statement a hold shows as \"pending\". Banks release holds automatically within 3 days. Step 2: if there are two settled charges, the agent creates a refund request via the payment gateway; the money arrives within 5–7 business days. Never promise compensation beyond the extra charge itself.",
     "2026-03-05", None),
    ("KB-005", "wrong_amount", "Charged amount differs from the order total",
     "Typical causes: bank currency-conversion fee, a promo code that did not apply to some items, shipping cost added at dispatch. The agent compares the order receipt against the actual charge. If the difference is on our side, the difference is refunded within 5–7 business days.",
     "2025-11-19", None),
    ("KB-006", "refund_status", "Refund status for a cancelled order",
     "After an order is cancelled, the refund is issued automatically within 5–7 business days. The clock starts at the moment of cancellation, not the moment of contact. If the deadline has passed, request a card statement for the period and open a request with the payment provider (their response SLA is up to 5 business days).",
     "2026-02-20", None),
    ("KB-007", "invoice_needed", "Documents for companies and sole traders",
     "A full invoice and receipt are prepared by the finance team within 1–2 business days of the request. Required details: company name, tax ID, address. Documents are emailed to the customer. A standard purchase receipt is available in the account, in the order details, right after payment.",
     "2025-09-30", None),
    ("KB-008", "subscription_cancel", "Cancelling the TechNova Plus subscription",
     "Cancellation: account → the Subscriptions section → TechNova Plus → \"Cancel auto-renewal\". The subscription stays active until the end of the paid period; partial refunds for unused days are not provided. If the customer claims they never subscribed — check the activation date and device, escalate to L2-Billing if needed.",
     "2026-03-14", None),
    ("KB-009", "subscription_cancel", "Turning off the Plus subscription",
     "The subscription can be turned off in the account: the Payments & rewards section → \"Manage subscription\". After switching it off, charges stop from the next day.",
     "2023-01-17", {"outdated": True, "contradicts": "KB-008"}),
    ("KB-010", "where_is_order", "Order statuses and dispatch times",
     "\"Being packed\" — the order is being assembled at the warehouse, normally up to 1 business day. The tracking number appears in the account on the evening of the dispatch day. \"Handed to carrier\" — the parcel is on its way. Delivery times: SwiftPost 1–3 days, PostLine 3–7 days. If \"being packed\" lasts over 2 business days — check stock availability.",
     "2026-01-09", None),
    ("KB-011", "delivery_delay", "Delivery delays: agent playbook",
     "Delivery times: SwiftPost 1–3 days, PostLine 3–7 days, CourierGo 2–5 days from dispatch. Tracking may update with a delay of up to 24 hours. If there is no movement for more than 24 hours after that, open a trace request with the carrier. Never promise an exact delivery date — only the carrier's estimated range.",
     "2026-02-27", None),
    ("KB-012", "delivery_delay", "Carrier delivery times",
     "Standard delivery times: SwiftPost 2–5 days, PostLine 7–10 days. In case of a delay, the customer is advised to wait until the end of the period and contact us again.",
     "2022-10-05", {"outdated": True, "contradicts": "KB-011"}),
    ("KB-013", "damaged_package", "Damaged parcel or item on receipt",
     "Mandatory: a damage report filed at the carrier's pickup point on receipt, plus photos of the packaging and the item. With the report the customer is entitled to a replacement or a full refund — processed within 3–7 business days. Without a report — escalate to L2-Logistics for case-by-case review. The claim against the carrier is filed by the store, not the customer.",
     "2026-03-01", None),
    ("KB-014", "change_address", "Changing the delivery address or pickup point",
     "Before dispatch: the address is changed free of charge by the agent in the CRM (order statuses \"new\", \"being packed\"). After dispatch: paid redirection at the carrier's rates, arranged by the customer in the carrier's app or by the agent on request. Changing the city after a PostLine dispatch is not possible.",
     "2025-12-12", None),
    ("KB-015", "marked_delivered_not_received", "Marked delivered, but the customer has no parcel",
     "Procedure: 1) confirm the pickup point or locker and whether someone in the household collected it; 2) open a trace request with the carrier — standard response time 3 business days; 3) if the carrier confirms the loss — replacement or full refund at the carrier's cost. During the trace the order is set to the \"trace\" status.",
     "2026-02-08", None),
    ("KB-016", "login_issue", "Account login problems",
     "Typical causes: wrong password (reset via \"Forgot password\"), the reset email in spam, logging in with an old phone number. After 5 failed attempts the login is locked for 30 minutes — it is not permanent. If the phone number changed and the email is inaccessible — identity verification via L2-Tech using the order number and full name.",
     "2026-01-22", None),
    ("KB-017", "password_reset", "Password reset email not arriving",
     "Steps: check the spam and promotions folders, add no-reply@technova.com to contacts, retry after 10 minutes. The limit is 3 emails per hour. If no emails arrive at all — check the address for typos; some providers are known to delay delivery by up to 15 minutes.",
     "2025-10-14", None),
    ("KB-018", "app_crash", "Mobile app crashes",
     "Known issue: version 3.2.1 (Android) crashes at the payment step — fixed in 3.2.2, recommend updating and clearing the cache. General playbook: update the app, restart the phone, reinstall. If that fails — request the device model, OS version and app version, escalate to L2-Tech with these details.",
     "2026-03-18", None),
    ("KB-019", "device_not_working", "Item not working right after purchase",
     "First 14 days after purchase: the customer chooses a replacement or a full refund with no diagnostics (a visual check at the pickup point is enough). After 14 days — warranty repair via a service centre. The agent files a \"defect\" claim with the order number; return shipping in this case is paid by the store.",
     "2026-02-15", None),
    ("KB-020", "warranty_claim", "Warranty service",
     "Warranty: 12 or 24 months depending on the product (stated on the product page and in the warranty card). Claims go to an authorised service centre; the list is in the warranty card and on the website under \"Service\". Diagnostics take up to 14 days. No receipt required — the purchase is confirmed by the order number. The warranty does not cover mechanical damage caused by the user.",
     "2026-01-30", None),
    ("KB-021", "exchange_item", "Exchanging an item",
     "An exchange is technically processed as a return plus a new order: the customer gets the right item faster and the warehouse holds no reserve. Any price difference is paid online or refunded to the card. The window is the same as for a standard return (14 days from purchase).",
     "2025-11-05", None),
    ("KB-022", "order_site_error", "Website errors at checkout",
     "Known issues: a 500 error after entering the address (fixed by clearing cookies), promo codes inactive on items discounted over 30%, the cart resetting when switching devices before sync. Workaround — ordering via the app. All reproducible bugs are tagged \"site-bug\" for the dev team.",
     "2026-02-25", None),
    ("KB-023", "praise", "Replying to a thank-you note",
     "Template: thank the customer for the feedback, forward the praise to the specific agent or team, invite them back. Never offer discounts or bonuses in exchange for positive feedback — that violates policy.",
     "2025-08-19", None),
]


def gen_kb(cfg):
    rows = []
    for kb_id, subcat, title, body, updated_at, sim in _A:
        from .catalog import SUBCAT_TO_CAT
        rows.append({
            "kb_id": kb_id,
            "category": SUBCAT_TO_CAT[subcat],
            "subcategory": subcat,
            "title": title,
            "language": "en",
            "body": body,
            "status": "active",  # deliberately: stale articles still look active
            "version": 1 if (sim and sim.get("outdated")) else 3,
            "updated_at": updated_at,
            "_sim": sim or {"outdated": False},
        })
    return rows
