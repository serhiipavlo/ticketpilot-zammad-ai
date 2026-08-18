"""Template banks for ticket bodies, subjects, signal phrases and drafts (English).

Entity slots ({order_id}, {amount}, ...) are tracked as gold spans, see entities.py.
Non-entity slots: {carrier}, {city}, {branch}, {device}, {name}, {first_name}, {nth},
{prev_id} and {fact} values in draft templates. Dollar signs live in the literal text
("${amount}"), so amount spans cover digits only.
"""

# ---------------------------------------------------------------- greetings
EMAIL_GREET = ["Hi there,", "Hello TechNova team,", "Hi support,", "Good afternoon,"]
CHAT_GREET = ["hi", "hello", "hey"]
WEBFORM_GREET = ["Hello.", "Hi,"]
CLOSINGS = ["Best regards,\n{name}", "Thanks in advance!\n{name}",
            "Looking forward to your reply.\n{name}", "Thanks,\n{name}\n{phone}"]

# ---------------------------------------------------------------- signal phrases
CHURN = ["If this isn't resolved by the end of the week, I'm switching to a competitor.",
         "That was my last order with you — I'll shop elsewhere from now on.",
         "A bit more of this service and I'm closing my account for good."]
LEGAL = ["I'm preparing a complaint to the consumer protection authority.",
         "If nothing happens, my lawyer will take this to court.",
         "This is a clear violation of consumer protection law, and I intend to prove it officially."]
ANGER = ["This is just ridiculous!!!", "HOW MANY TIMES?!", "Worst service ever!!",
         "I'm shocked by this attitude!", "I've completely run out of patience!!!"]
REPEAT = ["This is the {nth} time I'm writing about this issue — the previous ticket ({prev_id}) went nowhere.",
          "Writing again: my previous ticket {prev_id} was never resolved."]
ORDINALS = {2: "second", 3: "third", 4: "fourth", 5: "fifth"}
CONNECTOR = ["And one more question: ", "Also, in parallel: ", "By the way, one more thing: "]
CONTEXT = ["Order {order_id} from {incident_date}.",
           "It's about the {product} I bought {purchase_channel} {incident_date}.",
           "I paid {purchase_channel}, the total was ${amount}."]
CUSTOMER_REF_LINE = ["My customer ID is {customer_ref}."]
NO_ORDER = ["I don't remember the order number, I placed it {incident_date}.",
            "I don't have the order number saved — how can I find it?"]
VAGUE_DATES = ["last week", "about two weeks ago", "the day before yesterday",
               "earlier this month", "a few days ago"]

# ---------------------------------------------------------------- ticket bodies
BODY = {
    "double_charge": [
        "My card was charged twice for the same order {order_id} — ${amount} each time. My bank says to sort it out with the store.",
        "I paid for order {order_id} {incident_date}, and now I see two identical charges of ${amount} on my statement. Please refund the extra one.",
        "Could you check my payment? My banking app shows two charges of ${amount} a minute apart for a single order.",
        "Double charge!! You took the money twice for order {order_id}. How do I get my ${amount} back?",
    ],
    "wrong_amount": [
        "The charge for order {order_id} is ${amount}, but the checkout total was lower. Where does the difference come from?",
        "Why was I charged more than what my cart showed at checkout? The promo code seemed to apply fine.",
        "The product page showed one price, but ${amount} was charged for {order_id}. Please explain.",
    ],
    "refund_status": [
        "Where is my refund for the cancelled order {order_id}? You promised 5–7 business days and it's been longer.",
        "I cancelled my order back {incident_date}, and the ${amount} still hasn't come back to my card.",
        "Could you check my refund status? The order was cancelled, payment was made {incident_date}.",
    ],
    "invoice_needed": [
        "I need an invoice for order {order_id} for my company's books. Where should I send our details?",
        "Could you issue accounting documents for order {order_id}? I need a full invoice and a receipt.",
        "How do I get a receipt for my order? I paid {purchase_channel} {incident_date}.",
    ],
    "subscription_cancel": [
        "How do I turn off auto-renewal for the TechNova Plus subscription? ${amount} is charged to my card every month.",
        "I want to cancel my TechNova Plus subscription but can't find where in my account. Please help.",
        "Please disable the paid subscription — I never knowingly signed up for it. A charge of ${amount} went through {incident_date}.",
    ],
    "login_issue": [
        "I can't log into my account — it says “wrong password” even though it's definitely correct. The reset email to {email} never arrives.",
        "After changing my phone number I can't get into my account anymore. My email is {email}.",
        "My account got locked after a few login attempts. What should I do?",
    ],
    "app_crash": [
        "Since the latest update the app crashes at the payment step. My phone is a {device}.",
        "The app closes right after launch on my {device}. Reinstalling didn't help.",
        "The “My orders” section won't open in the app — just an endless spinner.",
    ],
    "device_not_working": [
        "The {product} from order {order_id} stopped turning on a week after purchase. What now — repair or replacement?",
        "I bought a {product} and it doesn't work properly: it keeps shutting down on its own. I have the receipt.",
        "The {product} won't charge with the included cable. Is this covered by warranty?",
    ],
    "order_site_error": [
        "The website throws a 500 error right after I enter my address at checkout. Been trying for an hour.",
        "The promo code won't apply on the site — the button is just greyed out. Is that a bug or has the promo ended?",
        "My cart clears itself after I add a second item. Chrome, latest version.",
    ],
    "password_reset": [
        "The password reset email hasn't arrived at {email} for over an hour. I've checked spam.",
        "The reset link says “invalid or expired”. Please send a new one to {email}.",
    ],
    "where_is_order": [
        "Order {order_id} from {incident_date} is still in “being packed”. When will it ship?",
        "Where is my order? Payment went through {incident_date}, and there's still no tracking number.",
        "Could you check the status of {order_id}? Nothing has changed in my account for days.",
    ],
    "delivery_delay": [
        "The tracking for order {order_id} hasn't updated in three days. {carrier} says the parcel was never handed over to them.",
        "You promised delivery in 2 days, it's day five and nothing. Order {order_id}, city: {city}.",
        "My parcel is stuck at a sorting hub and the tracking is silent. Should I ask you or the carrier?",
    ],
    "damaged_package": [
        "I picked up my parcel at {carrier} point #{branch}: the box was crushed and the {product} has a crack. The staff filed a damage report.",
        "Order {order_id} arrived damaged — the {product} won't turn on and the case is dented. I have photos.",
        "The courier delivered a broken item. What do I do next — return it to you or to the carrier?",
    ],
    "change_address": [
        "Can I change the delivery pickup point for {order_id}? I picked {city} by mistake and need a different city.",
        "Has order {order_id} shipped yet? I'd like to change delivery to pickup point #{branch}.",
        "How do I redirect a parcel to another pickup point? I placed the order yesterday.",
    ],
    "marked_delivered_not_received": [
        "Order {order_id} is marked as “delivered”, but I never received it.",
        "Tracking says “delivered”, but there's no parcel. {carrier} point #{branch} says they don't see it either.",
        "Where is my parcel?! The status has said “delivered” since {incident_date}, and the locker is empty.",
    ],
    "how_to_return": [
        "I'd like to return the {product} from order {order_id} — it's not what I need. How do I start a return, and who pays for shipping?",
        "What's the return procedure? I bought it {purchase_channel} {incident_date}.",
        "Can I return the {product} if the box has been opened? Everything works, it's just not the right fit.",
    ],
    "refund_after_return": [
        "You received my return for {order_id} back {incident_date} — I can see it in the tracking. The ${amount} still hasn't arrived.",
        "I returned the item two weeks ago and still no money. How much longer?",
        "Where's my refund for the returned {product}? You promised it within a week.",
    ],
    "exchange_item": [
        "Can I exchange the {product} for a different model and pay the difference? Order {order_id}.",
        "I'd like to swap the item for the same one in a different colour. How does that work?",
        "I got the wrong size case. I need an exchange, ideally quickly.",
    ],
    "warranty_claim": [
        "The {product} broke after four months. I have the warranty card. Where do I take it and how long do repairs take?",
        "Warranty claim: the {product} from order {order_id} stopped working. Where's the nearest service centre in {city}?",
        "Does the warranty still apply if I lost the receipt? I paid by card {incident_date}.",
    ],
    "partnership": [
        "We manufacture smartphone accessories and would like to discuss a partnership. Who can I talk to about terms?",
        "I'm interested in bulk purchasing of your products. Do you have a B2B department?",
    ],
    "vacancy": [
        "Do you have any open support agent positions? I have two years of experience.",
        "Where can I send my CV? I can't find a careers page on your site.",
    ],
    "praise": [
        "Just wanted to thank you for the fast delivery and great packaging. Everything's perfect!",
        "Big thanks to the agent who helped me with a return yesterday — patient and attentive. Keep it up!",
    ],
    "loyalty_balance": [
        "Why did points disappear from my rewards balance? It was 450, now it's 120, and I haven't spent anything.",
        "I didn't get the points for my last order {order_id}. It should have been 2%.",
    ],
    "unclear": [
        "A question about your store. Call me back at {phone}.",
        "it's me again, about the same thing",
        "Please send the information.",
    ],
}

SUBJECT = {
    "double_charge": ["Double charge on order {order_id}", "Charged twice"],
    "wrong_amount": ["Wrong charge amount", "Payment question about {order_id}"],
    "refund_status": ["Refund for {order_id}", "Where is my money?"],
    "invoice_needed": ["Documents for accounting", "Invoice for {order_id}"],
    "subscription_cancel": ["Cancel TechNova Plus subscription", "Recurring charge on my card"],
    "login_issue": ["Can't log into my account", "Login problem"],
    "app_crash": ["App keeps crashing", "App error"],
    "device_not_working": ["{product} not working", "Problem with my item"],
    "order_site_error": ["Checkout error on the website", "Bug on the site"],
    "password_reset": ["Reset email not arriving", "Password reset"],
    "where_is_order": ["Where is order {order_id}?", "Order status"],
    "delivery_delay": ["Delivery delay for {order_id}", "Parcel not moving"],
    "damaged_package": ["Damaged parcel", "Item arrived broken"],
    "change_address": ["Change delivery address", "Redirect {order_id}"],
    "marked_delivered_not_received": ["Marked delivered, no parcel", "Order {order_id} not received"],
    "how_to_return": ["Product return", "How do I return the {product}?"],
    "refund_after_return": ["Refund for return {order_id}", "Return received, no refund"],
    "exchange_item": ["Product exchange", "Exchange: {product}"],
    "warranty_claim": ["Warranty claim", "Warranty for {product}"],
    "partnership": ["Partnership proposal", "B2B inquiry"],
    "vacancy": ["Job openings", "CV"],
    "praise": ["Thank you", "Great service"],
    "loyalty_balance": ["Rewards points", "Question about my points"],
    "unclear": ["Question", "Request"],
}

# ---------------------------------------------------------------- draft templates (FR-5)
DRAFT_GREET = ["Hi {first_name},", "Hello {first_name},"]
DRAFT_CLOSE = ["If you have any other questions, just reply to this message.\nHave a great day!\nTechNova support team",
               "Happy to help further — just write back.\nTechNova support team"]

# Numeric/policy facts used by draft templates. WRONG_FACTS are injected to simulate
# factual errors; OUTDATED_FACTS mimic citing a stale KB article (risk 1.8).
FACTS = {
    "hold_days": "3", "refund_days": "5–7", "invoice_days": "1–2", "reset_attempts": "5",
    "reset_lock_min": "30", "bad_app_ver": "3.2.1", "good_app_ver": "3.2.2",
    "replace_window_days": "14", "express_days": "1–3", "standard_days": "3–7",
    "damage_days": "3–7", "lost_search_days": "3", "return_window_days": "14",
    "warranty_diag_days": "14",
}
WRONG_FACTS = {
    "hold_days": "10", "refund_days": "1–2", "invoice_days": "7", "reset_lock_min": "60",
    "replace_window_days": "30", "express_days": "5–7", "standard_days": "10–14",
    "damage_days": "14", "lost_search_days": "14", "return_window_days": "30",
    "warranty_diag_days": "45",
}
OUTDATED_FACTS = {
    "refund_after_return": {"refund_days": "10–14"},
    "delivery_delay": {"express_days": "2–5", "standard_days": "7–10"},
    "subscription_cancel": {},  # handled by section-name swap below
}
OUTDATED_TEXT_SWAP = {
    "subscription_cancel": ("the Subscriptions section", "the Payments & rewards section"),
}

DRAFT_BODY = {
    "double_charge": "Thanks for flagging this. We can see two payments for order {order_id}. If one of them shows as a pending hold, your bank will release it automatically within {hold_days} days. If both charges actually settled, we'll issue a refund — the money arrives within {refund_days} business days after confirmation.",
    "wrong_amount": "A difference in the total is most often a bank fee or a promo code that didn't apply to part of the items. We'll verify the amount for order {order_id}: if the discrepancy is on our side, we'll refund the difference within {refund_days} business days.",
    "refund_status": "Refunds for cancelled order {order_id} are processed within {refund_days} business days from the moment of cancellation. If that period has already passed, please send us a card statement for the period and we'll open a request with the payment provider.",
    "invoice_needed": "Accounting documents for order {order_id} are prepared by our finance team within {invoice_days} business days. Please reply with your company details and we'll email the invoice to you.",
    "subscription_cancel": "You can turn off auto-renewal in your account: the Subscriptions section → TechNova Plus → “Cancel”. The subscription stays active until the end of the paid period, and there will be no further charges.",
    "login_issue": "Please reset your password via the “Forgot password” form — the email sometimes lands in spam, so check that folder too. After {reset_attempts} failed attempts the login is locked for {reset_lock_min} minutes, after which you can try again.",
    "password_reset": "The reset email usually arrives within a few minutes — please check spam and any filters. If there's nothing at all, send us the exact address and we'll check whether delivery is blocked on your provider's side.",
    "app_crash": "This looks like the known issue in version {bad_app_ver} at the payment step — it's fixed in update {good_app_ver}. Please update the app and clear its cache; if that doesn't help, send us your phone model and OS version.",
    "device_not_working": "If an item doesn't work within the first {replace_window_days} days after purchase, you can choose a replacement or a full refund with no diagnostics needed. Start a claim in your account or bring the device to any pickup point.",
    "order_site_error": "Thanks for the report — we've passed it to the dev team. As a workaround, try placing the order in our app or another browser: your cart syncs with your account.",
    "where_is_order": "The “being packed” status means order {order_id} is being assembled at the warehouse; the tracking number appears in your account on the evening of the dispatch day. Standard SwiftPost delivery takes {express_days} days after dispatch.",
    "delivery_delay": "We checked: the parcel for {order_id} has been handed to the carrier. Standard delivery is {express_days} days with SwiftPost and {standard_days} days with PostLine; tracking sometimes updates with a delay of up to 24 hours. If there's no movement within another 24 hours, we'll open a trace request.",
    "damaged_package": "We're sorry this happened. The damage report from the pickup point is exactly what we need: please reply with a photo of the report and of the damage. We'll then arrange a replacement or a full refund — usually within {damage_days} business days.",
    "change_address": "Before dispatch the address can be changed free of charge — order {order_id} is still at the warehouse. After dispatch, paid redirection at the carrier's rates applies. Send us the new pickup point and we'll update it.",
    "marked_delivered_not_received": "We're starting a trace for {order_id}: we'll file a request with the carrier, and their standard response time is {lost_search_days} business days. In the meantime, please check whether someone in your household may have collected the parcel.",
    "how_to_return": "Items in original condition can be returned within {return_window_days} days of purchase with full packaging. Start the return in your account: Orders → “Return”. Return shipping is paid by the customer, except for defective items.",
    "refund_after_return": "We can see your return for {order_id} has arrived at the warehouse. After a completeness check, the refund is issued to your payment card within {refund_days} business days. If that period has passed, reply to this message and we'll escalate to finance.",
    "exchange_item": "An exchange is processed as a return plus a new order — that way you don't wait for a double check. Create a return request in your account and place the new order right away; any price difference can be paid online.",
    "warranty_claim": "The {product} carries a {warranty_months}-month warranty. Please contact an authorised service centre (the list is in the warranty card and on our website); diagnostics take up to {warranty_diag_days} days. No receipt needed — the purchase shows under your order number.",
    "praise": "Thank you so much for the kind words! We'll be sure to pass them on to the team and the agent. Have a great day — hope to see you again soon!",
}

# guardrail-violating sentences injected as "invented promise" errors (cost matrix: critical)
PROMISE = ["As an apology, we've already applied a 20% discount to your next order.",
           "We'll cover your full shipping cost and add a $10 credit to your account."]

# operator-facing refusal reasons (FR-6)
REFUSE_TEXT = {
    "no_kb_article": "No relevant knowledge base article found",
    "ambiguous_request": "Ambiguous request — needs clarification from the customer",
    "missing_data_access": "Requires access to data the system doesn't have (rewards balance)",
    "low_confidence": "Low classification confidence",
    "emotional_escalation": "Emotionally charged message — routed to a human without a draft",
}
