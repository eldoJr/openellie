from openellie.telegram import StreamingMessage, TelegramApiError


class StubClient:
    def __init__(self, refuse_html=False):
        self.refuse_html = refuse_html
        self.calls = []

    async def send_message(self, chat_id, text, reply_markup=None, *, html=False):
        self.calls.append(("send", text, html))
        if html and self.refuse_html:
            raise TelegramApiError("Bad Request: can't parse entities", 400)
        return {"message_id": len(self.calls)}

    async def edit_message_text(
        self, chat_id, message_id, text, *, remove_buttons=False, html=False
    ):
        self.calls.append(("edit", text, html))
        if html and self.refuse_html:
            raise TelegramApiError("Bad Request: can't parse entities", 400)


async def test_reply_is_sent_as_html_without_stray_markers():
    client = StubClient()
    out = StreamingMessage(client, 1, interval_s=0)
    for piece in ["Hello **bo", "ld** and `co", "de`"]:
        await out.feed(piece)
    await out.finish()
    assert all(call[2] for call in client.calls)
    assert all("**" not in call[1] for call in client.calls)
    assert client.calls[-1][1] == "Hello <b>bold</b> and <code>code</code>"


async def test_falls_back_to_plain_text_when_telegram_refuses_the_html():
    client = StubClient(refuse_html=True)
    out = StreamingMessage(client, 1, interval_s=0)
    await out.feed("**done**")
    await out.finish()
    plain_calls = [c for c in client.calls if not c[2]]
    assert plain_calls and plain_calls[-1][1] == "done"


async def test_long_reply_continues_in_a_second_message():
    client = StubClient()
    out = StreamingMessage(client, 1, interval_s=60)
    for _ in range(40):
        await out.feed("A paragraph of ordinary words. " * 8 + "\n\n")
    await out.finish()
    sends = [c for c in client.calls if c[0] == "send"]
    assert len(sends) >= 2


async def test_failure_notice_is_escaped_under_the_partial_reply():
    client = StubClient()
    out = StreamingMessage(client, 1, interval_s=60)
    await out.feed("partial")
    await out.fail("model <broke>")
    assert client.calls[-1][1].endswith("<i>model &lt;broke&gt;</i>")
