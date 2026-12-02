import pytest

from backend.agents.intent_classifier import Intent, classify_intent, detect_sentiment

CASES = [
    ("Hi, where is my order?", Intent.ORDER_STATUS),
    ("Where is my order ORD1001?", Intent.ORDER_STATUS),
    ("can u track my package", Intent.ORDER_STATUS),
    ("When will it arrive?", Intent.DELIVERY_ESTIMATE),
    ("what is the estimated delivery date", Intent.DELIVERY_ESTIMATE),
    ("Why is it delayed?", Intent.ORDER_DELAY),
    ("my order hasnt arrived yet", Intent.ORDER_DELAY),
    ("I want to cancel my order", Intent.ORDER_CANCELLATION),
    ("pls cancle ORD1003", Intent.ORDER_CANCELLATION),
    ("I want a refund", Intent.REFUND_REQUEST),
    ("i need my money back", Intent.REFUND_REQUEST),
    ("I want to return this item", Intent.RETURN_REQUEST),
    ("I was charged twice for my order", Intent.PAYMENT_ISSUE),
    ("my payment failed", Intent.PAYMENT_ISSUE),
    ("the mug I received is damaged", Intent.DAMAGED_PRODUCT),
    ("item arrived broken", Intent.DAMAGED_PRODUCT),
    ("you sent me the wrong item", Intent.WRONG_PRODUCT),
    ("What is your refund policy?", Intent.GENERAL_FAQ),
    ("what is the return policy", Intent.GENERAL_FAQ),
    ("do you ship internationally", Intent.SHIPPING_INFORMATION),
    ("is there a warranty on the headphones", Intent.PRODUCT_INFORMATION),
    ("this is the worst service ever", Intent.CUSTOMER_COMPLAINT),
    ("let me talk to a human", Intent.HUMAN_SUPPORT),
    ("connect me to a representative", Intent.HUMAN_SUPPORT),
    ("how long does it take to deliver ORD1001", Intent.DELIVERY_ESTIMATE),
]


@pytest.mark.parametrize("text,expected", CASES)
def test_intent(text, expected):
    assert classify_intent(text).intent == expected


def test_unrelated_message_has_low_confidence():
    result = classify_intent("what's the capital of France")
    assert result.intent == Intent.GENERAL_FAQ and result.confidence < 0.6


def test_bare_order_id_is_low_confidence_so_context_can_decide():
    assert classify_intent("ORD1001.").confidence < 0.6


def test_sentiment():
    assert detect_sentiment("THIS IS UNACCEPTABLE!!") == "frustrated"
    assert detect_sentiment("this is the worst") == "frustrated"
    assert detect_sentiment("thanks a lot") == "grateful"
    assert detect_sentiment("where is my order") == "neutral"


@pytest.mark.parametrize("text,expected", [
    ("hi, wher is my ordr", Intent.ORDER_STATUS),
    ("wheres my package", Intent.ORDER_STATUS),
    ("wen will it arrive", Intent.DELIVERY_ESTIMATE),
])
def test_typos_in_phrases(text, expected):
    assert classify_intent(text).intent == expected
