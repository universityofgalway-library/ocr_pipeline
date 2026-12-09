"""Tests for main.generate_alto_with_retries: what gets logged as an error and when."""
import main


class FakeCheck:
    """Pretends the core folders hold `batches` batches; each generate() call processes one."""

    def __init__(self, batches):
        self.batches = batches

    def is_json_folder_empty(self):      # True means "has batches to process", as in utils/check.py
        return self.batches > 0

    def is_images_folder_empty(self):
        return self.batches > 0


class FakeLog:
    def __init__(self):
        self.errors, self.processing_messages = [], []

    def error(self, message):
        self.errors.append(message)

    def processing(self, message):
        self.processing_messages.append(message)


def run(check, generate, max_retries=3):
    log, sleeps = FakeLog(), []
    result = main.generate_alto_with_retries(check, log, max_retries, 7, generate=generate, sleep=sleeps.append)
    return result, log, sleeps


def test_successful_run_logs_no_error():
    check = FakeCheck(batches=2)
    calls = []

    def generate():
        calls.append(1)
        check.batches -= 1

    result, log, _ = run(check, generate)

    assert result is True
    assert len(calls) == 2
    assert log.errors == []
    assert any("finished" in m for m in log.processing_messages)


def test_nothing_to_process_logs_one_error_and_does_not_generate():
    def generate():
        raise AssertionError("must not be called")

    result, log, sleeps = run(FakeCheck(batches=0), generate)

    assert result is False
    assert len(log.errors) == 1 and "Nothing to generate ALTO XML from" in log.errors[0]
    assert sleeps == []


def test_error_is_retried_and_run_recovers():
    check = FakeCheck(batches=1)
    attempts = []

    def generate():
        attempts.append(1)
        if len(attempts) == 1:
            raise FileNotFoundError("image missing")
        check.batches -= 1

    result, log, sleeps = run(check, generate)

    assert result is True
    assert len(attempts) == 2
    assert log.errors == ["Error encountered: image missing", "Retrying in 7 seconds..."]
    assert 7 in sleeps
    assert any("finished" in m for m in log.processing_messages)


def test_gives_up_after_max_retries():
    def generate():
        raise ValueError("bad JSON")

    result, log, _ = run(FakeCheck(batches=1), generate, max_retries=2)

    assert result is True
    assert log.errors == ["Error encountered: bad JSON", "Retrying in 7 seconds...",
                          "Error encountered: bad JSON", "Failed to run after 2 retries. Exiting."]
    assert not any("finished" in m for m in log.processing_messages)
