from __future__ import annotations

import json
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from typing import Any


def send_report_email(
    cfg: dict[str, Any],
    recipient: str,
    subject: str,
    body_text: str,
    pdf_bytes: bytes,
    filename: str,
) -> dict[str, Any]:
    host = (cfg.get("smtp_host") or "").strip()
    port = int(cfg.get("smtp_port") or 587)
    user = (cfg.get("smtp_user") or "").strip()
    password = cfg.get("smtp_password") or ""
    sender = (cfg.get("smtp_from") or user).strip()
    use_tls = bool(cfg.get("smtp_tls", True))

    if not host or not sender:
        raise ValueError("SMTP Host and Sender Email must be configured in Admin Panel.")

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = recipient.strip()
    msg["Subject"] = subject
    msg.set_content(body_text)
    msg.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename=filename)

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            if user and password:
                server.login(user, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            if use_tls:
                server.starttls()
            if user and password:
                server.login(user, password)
            server.send_message(msg)

    return {"ok": True, "message": f"Email sent to {recipient.strip()}"}


def _multipart_post(url: str, fields: dict[str, str], file_field: str, filename: str, file_bytes: bytes, mime: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    boundary = "----CliniViewBoundary987654"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req_headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        raise ValueError(f"API error ({exc.code}): {err_body}")


def send_report_telegram(
    cfg: dict[str, Any],
    chat_id: str,
    caption: str,
    pdf_bytes: bytes,
    filename: str,
) -> dict[str, Any]:
    token = (cfg.get("telegram_bot_token") or "").strip()
    target_chat = (chat_id or cfg.get("telegram_default_chat_id") or "").strip()
    if not token or not target_chat:
        raise ValueError("Telegram Bot Token and Chat ID are required (configure in Admin Panel).")

    url = f"https://api.telegram.org/bot{token}/sendDocument"
    res = _multipart_post(
        url=url,
        fields={"chat_id": target_chat, "caption": caption[:1024]},
        file_field="document",
        filename=filename,
        file_bytes=pdf_bytes,
        mime="application/pdf",
    )
    if not res.get("ok"):
        raise ValueError(f"Telegram failed: {res}")
    return {"ok": True, "message": f"Report sent via Telegram to chat {target_chat}"}


def send_report_whatsapp(
    cfg: dict[str, Any],
    phone: str,
    caption: str,
    pdf_bytes: bytes,
    filename: str,
) -> dict[str, Any]:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if not digits:
        raise ValueError("Recipient phone number (with country code, e.g. 919876543210) is required.")

    provider = cfg.get("whatsapp_provider") or "wa_web_link"
    if provider == "wa_web_link":
        wa_url = f"https://wa.me/{digits}?text={urllib.parse.quote(caption)}"
        return {
            "ok": True,
            "mode": "wa_web_link",
            "wa_url": wa_url,
            "message": "WhatsApp Web link ready.",
        }

    phone_id = (cfg.get("whatsapp_phone_number_id") or "").strip()
    access_token = (cfg.get("whatsapp_access_token") or "").strip()
    if not phone_id or not access_token:
        raise ValueError("WhatsApp Phone Number ID and Access Token must be configured in Admin Panel.")

    # Step 1: Upload PDF media
    media_url = f"https://graph.facebook.com/v19.0/{phone_id}/media"
    media_res = _multipart_post(
        url=media_url,
        fields={"messaging_product": "whatsapp"},
        file_field="file",
        filename=filename,
        file_bytes=pdf_bytes,
        mime="application/pdf",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    media_id = media_res.get("id")
    if not media_id:
        raise ValueError(f"WhatsApp media upload failed: {media_res}")

    # Step 2: Send document message
    msg_url = f"https://graph.facebook.com/v19.0/{phone_id}/messages"
    payload = json.dumps(
        {
            "messaging_product": "whatsapp",
            "to": digits,
            "type": "document",
            "document": {"id": media_id, "filename": filename, "caption": caption[:1024]},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        msg_url,
        data=payload,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        raise ValueError(f"WhatsApp send error ({exc.code}): {err_body}")

    return {"ok": True, "mode": "meta_cloud", "message": f"Report sent via WhatsApp to +{digits}"}
