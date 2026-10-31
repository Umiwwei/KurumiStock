from app.tracing import LangfuseTracer, NoopTracer, create_tracer


class FakeObservation:
    def __init__(self, log, **fields):
        self.log, self.fields = log, fields
        log.append(fields)

    def start_observation(self, **fields):
        return FakeObservation(self.log, **fields)

    def update(self, **fields):
        self.fields.update(fields)

    def end(self):
        self.fields["ended"] = True


class FakeLangfuse:
    def __init__(self):
        self.log = []

    def start_observation(self, **fields):
        return FakeObservation(self.log, **fields)


def test_every_observation_carries_prompt_ref():
    client = FakeLangfuse()
    turn = LangfuseTracer(client).turn(user_id=1, conversation_id="c", prompt_ref="system@3", input="hi")
    gen = turn.child("model", "generation", model="m")
    gen.end(output="ok")
    turn.child("get_positions", "tool", input={}).end()
    turn.end(output="ok")
    assert [o["metadata"]["prompt"] for o in client.log] == ["system@3"] * 3
    assert client.log[1]["as_type"] == "generation" and client.log[1]["ended"]


def test_tracing_failures_do_not_break_the_turn():
    class Broken:
        def start_observation(self, **_):
            raise RuntimeError("langfuse down")

    span = LangfuseTracer(Broken()).turn(user_id=1, conversation_id="c", prompt_ref="system@1", input="hi")
    span.child("model", "generation").end(output="x")
    span.end()


def test_disabled_without_full_configuration():
    assert isinstance(create_tracer(None, "s", "h"), NoopTracer)
    assert isinstance(create_tracer("p", None, "h"), NoopTracer)


def test_langfuse_init_failure_falls_back_to_noop(monkeypatch):
    import langfuse

    def boom(**_):
        raise RuntimeError("bad config")

    monkeypatch.setattr(langfuse, "Langfuse", boom)
    assert isinstance(create_tracer("p", "s", "h"), NoopTracer)
