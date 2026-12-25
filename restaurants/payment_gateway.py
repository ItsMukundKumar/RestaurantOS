import hashlib
import hmac
import os

import razorpay


class PaymentConfigurationError(Exception):
    pass


class PaymentProviderError(Exception):
    pass


def _client_credentials():
    mode = os.environ.get("RAZORPAY_MODE", "test").strip().lower()
    key_id = os.environ.get("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "")
    expected_prefix = {"test": "rzp_test_", "live": "rzp_live_"}.get(mode)
    if not expected_prefix:
        raise PaymentConfigurationError("RAZORPAY_MODE must be test or live.")
    if not key_id or not key_secret or not key_id.startswith(expected_prefix):
        raise PaymentConfigurationError(
            f"Configure matching Razorpay {mode} credentials in the environment."
        )
    return key_id, key_secret


def get_client():
    key_id, key_secret = _client_credentials()
    return razorpay.Client(auth=(key_id, key_secret))


def get_public_key_id():
    key_id, _ = _client_credentials()
    return key_id


def create_order(amount_paise, currency, receipt, notes):
    try:
        result = get_client().order.create(
            {
                "amount": amount_paise,
                "currency": currency,
                "receipt": receipt,
                "notes": notes,
            }
        )
    except PaymentConfigurationError:
        raise
    except Exception as exc:
        raise PaymentProviderError("Razorpay could not create the payment order.") from exc
    if (
        not isinstance(result, dict)
        or not isinstance(result.get("id"), str)
        or result.get("amount") != amount_paise
        or result.get("currency") != currency
    ):
        raise PaymentProviderError("Razorpay returned an invalid payment order.")
    return result


def fetch_payment(payment_id):
    try:
        return get_client().payment.fetch(payment_id)
    except PaymentConfigurationError:
        raise
    except Exception as exc:
        raise PaymentProviderError("Razorpay could not verify the payment.") from exc


def verify_checkout_signature(provider_order_id, payment_id, signature):
    _, key_secret = _client_credentials()
    message = f"{provider_order_id}|{payment_id}".encode()
    expected = hmac.new(key_secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_webhook_signature(raw_body, signature):
    secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    if not secret:
        raise PaymentConfigurationError("Configure RAZORPAY_WEBHOOK_SECRET.")
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
