from fastapi import APIRouter, BackgroundTasks, Form
from fastapi.responses import PlainTextResponse

from services import ussd_v2
from services.ussd_handler import handle_ussd

router = APIRouter(prefix="/api", tags=["ussd"])


@router.post("/ussd", response_class=PlainTextResponse)
def ussd_webhook(
    background: BackgroundTasks,
    sessionId: str = Form(...),
    phoneNumber: str = Form(...),
    serviceCode: str = Form(...),
    text: str = Form(""),
):
    """Africa's Talking posts form-encoded fields on every screen of a session.
    `text` accumulates every input the user has entered so far, joined by '*'
    (e.g. "1*3*2").

    **Must respond within 10 seconds, and the budget is 3** (`CLAUDE.md`).
    The decision tree is pure and the database work is two or three queries,
    but the final turn also owes the miner an SMS and the facility a pre-alert
    — three outbound calls with 10-second timeouts each, which measured 6
    seconds against a merely slow gateway and could reach 30. This docstring
    claimed "no network calls, so this is effectively instant" while that was
    happening.

    `background.add_task` is what makes the claim true: FastAPI runs those
    tasks after the response has gone back to the gateway, so the sending
    cannot cost the miner the screen that tells him where to go. The screening
    is committed before any send either way.

    **One branch, on `USSD_V2_ENABLED`, defaulting to false.** With the flag
    set, the turn goes to `services/ussd_v2.py`: the participant code, the
    consent keypress, the active instrument's questions rendered from the
    content store, and the v2 pipeline. Without it, nothing changes and the
    prototype handler below runs exactly as it did.

    The branch is here rather than inside `handle_ussd`, so that
    `services/ussd_handler.py` is untouched by the switch — the fallback has
    to be a path nobody edited, or it is not a fallback. Switching back is
    one environment variable and no deploy.

    `defer` is not threaded into the v2 handler because it sends nothing: v2
    reports which message codes *would* go out and records that none did
    (item 1.6b). When sending lands, it lands on the outbox in
    `services/notification_outbox.py`, which is durable rather than deferred.
    """
    if ussd_v2.enabled():
        return ussd_v2.handle(sessionId, phoneNumber, text)
    return handle_ussd(sessionId, phoneNumber, text, defer=background.add_task)
