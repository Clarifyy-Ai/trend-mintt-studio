from web_auth import authorize
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tmi.paths import project_root
from tmi.studio import Studio
from tmi.tools import voice, voice_mode as vm
from tmi.web.server import create_app

STATIC = Path(__file__).resolve().parents[1] / "tmi" / "web" / "static"
REAL_MODEL_ROOT = Path.home() / "AppData" / "Local" / "TrendMinttStudio" / "data" / "models" / "whisper"
SPEND = {"kind": "spend", "approval": {"id": "a1", "provider": "openai", "operation": "image", "amount_usd": 0.04,
                                       "note": "Generate an image"}}
CONFIRM = {"kind": "confirm", "title": "Post this tweet?", "detail": "Hello world"}


# ---------------- spoken command parsing ----------------
@pytest.mark.parametrize("text", ["approve 4 cents", "Approve four cents.", "yes, approve $0.04", "approve 0.04 dollars",
                                  "అవును approve 4 cents"])
def test_paid_approval_needs_exact_amount(text):
    assert vm.interpret(text, SPEND)["action"] == "approve"


@pytest.mark.parametrize("text", ["approve", "yes do it", "approve 5 cents", "yes", "అవును", "approve forty cents"])
def test_paid_approval_without_amount_is_refused(text):
    r = vm.interpret(text, SPEND)
    assert r["action"] == "need_amount" and "approve 4 cents" in r["say"]


def test_amount_phrases():
    assert vm.amount_phrase(0.04) == "4 cents" and vm.amount_phrase(0.01) == "1 cent"
    assert vm.amount_phrase(0.001) == "1 cent"  # sub-cent rounds up to a sayable minimum
    assert vm.amount_phrase(1.2) == "1 dollar 20 cents" and vm.amount_phrase(2) == "2 dollars"
    big = {"kind": "spend", "approval": {"amount_usd": 1.2}}
    assert vm.interpret("approve one dollar twenty cents", big)["action"] == "approve"
    assert vm.interpret("approve $1.20", big)["action"] == "approve"
    assert vm.interpret("approve 1 dollar", big)["action"] == "need_amount"


@pytest.mark.parametrize("text", ["deny", "no", "cancel", "వద్దు", "no don't approve 4 cents", "కాదు"])
def test_deny_words_win(text):
    assert vm.interpret(text, SPEND)["action"] == "deny"
    assert vm.interpret(text, CONFIRM, card_read=True)["action"] == "deny"


@pytest.mark.parametrize("text", ["approve", "yes do it", "అవును", "go ahead", "సరే"])
def test_confirm_needs_card_read_first(text):
    assert vm.interpret(text, CONFIRM, card_read=False)["action"] == "need_read"
    assert vm.interpret(text, CONFIRM, card_read=True)["action"] == "approve"


@pytest.mark.parametrize("kind", ["secret", "password", "otp"])
@pytest.mark.parametrize("text", ["approve", "my password is hunter2", "1 2 3 4 5 6", "yes do it", "అవును"])
def test_password_and_otp_never_accept_voice(kind, text):
    r = vm.interpret(text, {"kind": kind, "key_name": "X"}, card_read=True)
    assert r["action"] == "type_required" and "type it in the box" in r["say"]


def test_stop_words():
    for t in ("stop", "Stop!", "ఆపు", "stop it now"):
        assert vm.interpret(t)["action"] == "stop"
    assert vm.interpret("what is a bus stop near me and how far is it")["action"] == "none"
    assert vm.interpret("hello there")["action"] == "none"
    assert vm.interpret("stop", CONFIRM)["action"] == "stop"


def test_card_speech_reads_full_card():
    s = vm.card_speech(SPEND)
    assert "4 cents" in s and "approve 4 cents" in s and "openai" in s
    c = vm.card_speech({"kind": "confirm", "title": "Send email to bob?", "detail": "Subject: hi\nBody text"})
    assert "Send email to bob" in c and "Body text" in c
    assert "type it in the box" in vm.card_speech({"kind": "secret"})
    assert vm.speech_text("**Hi** `x` [a](http://b)") == "Hi x a"


# ---------------- VAD (the browser code, run in node) ----------------
NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_vad_segmentation_in_node():
    script = """
const { VadSegmenter, encodeWav } = require(process.argv[1]);
const out = {};
function run(frames, opts) { const s = new VadSegmenter(opts); const ev = []; frames.forEach((r, i) => { const e = s.push(r, i * 20); if (e) ev.push([e, i * 20]); }); return ev; }
const q = (n) => Array(n).fill(0.003), loud = (n) => Array(n).fill(0.08);
out.utter = run([...q(50), ...loud(50), ...q(70)]);             // 1 s speech then 1.4 s silence
out.blip = run([...q(50), ...loud(5), ...q(50)]);               // 100 ms click -> no utterance
out.pause = run([...q(50), ...loud(30), ...q(40), ...loud(30), ...q(70)]); // 0.8 s gap inside one utterance
out.two = run([...q(50), ...loud(30), ...q(70), ...loud(30), ...q(70)]);
const s = new VadSegmenter(); s.boost = 2.5; out.boostThr = s.threshold();
out.maxlen = run([...q(10), ...loud(2000)], { maxUtterMs: 5000 });
const w = encodeWav([new Float32Array(48000)], 48000, 16000); out.wavLen = w.length; out.riff = String.fromCharCode(...w.slice(0, 4));
console.log(JSON.stringify(out));
"""
    res = subprocess.run([NODE, "-e", script, str(STATIC / "vad.js")], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, res.stderr
    o = json.loads(res.stdout)
    assert [e for e, _ in o["utter"]] == ["start", "end"]
    start, end = o["utter"][0][1], o["utter"][1][1]
    assert 1000 + 250 <= start <= 1000 + 300 and 2000 + 1200 - 40 <= end <= 2000 + 1200 + 40   # ends ~1.2 s after speech stops
    assert [e for e, _ in o["blip"]] == ["discard"]
    assert [e for e, _ in o["pause"]] == ["start", "end"]
    assert [e for e, _ in o["two"]] == ["start", "end", "start", "end"]
    assert o["boostThr"] > 0.012 * 2.4
    assert [e for e, _ in o["maxlen"]].count("end") >= 2
    assert o["riff"] == "RIFF" and o["wavLen"] == 44 + 16000 * 2


# ---------------- endpoints ----------------
def _client(tmp_path, live=False, **opts):
    env = {"TMI_PROVIDER_MODE": "live" if live else "mock", "TMI_BUDGET_USD": "10",
           "ELEVENLABS_API_KEY": "el-fake-key-123456" if live else ""}
    desk = Studio.open(project_root(), data_path=tmp_path, env_file=tmp_path / "missing.env",
                       environ=env, use_process_env=False)
    app = create_app(desk)
    app.state.voice_options = opts
    client = TestClient(app)
    authorize(client)
    return client, desk


def test_mode_endpoints_flow(tmp_path):
    spoken = []

    def sapi(text, dest, v):
        spoken.append(text)
        Path(dest).write_bytes(b"RIFFfake")

    c, desk = _client(tmp_path, local_runner=lambda p, lang, m: {"text": "approve 4 cents", "language": "en"},
                      sapi_runner=sapi, sapi_check=lambda: True)
    st = c.get("/api/voice/mode/status").json()
    assert st["stt"]["ready"] and st["sapi"] and not st["eleven_available"]
    t = c.post("/api/voice/transcribe", files={"file": ("speech.wav", b"RIFF....", "audio/wav")}).json()
    assert t["text"] == "approve 4 cents" and t["provider"] == "local"
    assert c.post("/api/voice/mode/interpret", json={"text": t["text"], "pending": SPEND}).json()["action"] == "approve"
    assert c.post("/api/voice/mode/interpret", json={"text": "approve", "pending": SPEND}).json()["action"] == "need_amount"
    assert c.post("/api/voice/mode/interpret", json={"text": "approve", "pending": {"kind": "secret"}}).json()["action"] == "type_required"
    card = c.post("/api/voice/mode/card", json={"pending": CONFIRM}).json()["say"]
    assert "Post this tweet" in card
    r = c.post("/api/voice/mode/speak", json={"text": "**Hello** there"}).json()
    assert r["status"] == "ok" and r["url"].startswith("/media/") and spoken == ["Hello there"]
    assert c.get(r["url"]).status_code == 200
    te = c.post("/api/voice/mode/speak", json={"text": "నమస్కారం, మీరు ఎలా ఉన్నారు?"}).json()
    assert te["status"] == "unsupported" and "ElevenLabs" in te["say"] and len(spoken) == 1


def test_mode_speak_never_calls_paid_provider(tmp_path):
    calls = []
    c, desk = _client(tmp_path, live=True, sapi_runner=lambda t, d, v: Path(d).write_bytes(b"RIFF"),
                      sapi_check=lambda: True)
    c.app.state.voice_transport = lambda *a, **k: calls.append(a)
    r = c.post("/api/voice/mode/speak", json={"text": "Hello"}).json()
    assert r["provider"] == "sapi" and not calls
    assert c.get("/api/voice/mode/status").json()["eleven_available"]
    assert not desk.db.list_approvals() if hasattr(desk.db, "list_approvals") else True


def test_model_prepare_progress(tmp_path):
    def fake_download(repo, d):
        assert repo == "Systran/faster-whisper-small"
        (d / "config.json").write_text("{}")
        (d / "model.bin").write_bytes(b"x" * 10)

    c, desk = _client(tmp_path, downloader=fake_download)
    if not voice.faster_whisper_available():
        assert c.post("/api/voice/mode/prepare").status_code == 400
        return
    c.post("/api/voice/mode/prepare")
    import time
    for _ in range(50):
        st = c.get("/api/voice/mode/status").json()["stt"]
        if st["ready"]:
            break
        time.sleep(0.05)
    assert st["ready"] and st["progress"] == 1.0 and str(tmp_path) in st["path"]


def test_voice_ui_assets_served(tmp_path):
    c, _ = _client(tmp_path)
    html = c.get("/static/index.html").text
    assert "voiceModeBtn" in html and "/static/voice_mode.js" in html and "/static/vad.js" in html
    js = c.get("/static/voice_mode.js").text
    assert "type it in the box" in js and "/api/voice/mode/interpret" in js and "ctrlKey" in js
    assert "cdn" not in js.lower() and "cdn" not in c.get("/static/vad.js").text.lower()


# ---------------- real local speech-to-text (free) ----------------
@pytest.mark.skipif(not (voice.faster_whisper_available() and voice.sapi_available()
                         and (REAL_MODEL_ROOT / "small" / "model.bin").is_file()),
                    reason="needs faster-whisper, Windows SAPI and the downloaded small model")
def test_real_local_stt_on_sapi_english(tmp_path):
    c, desk = _client(tmp_path)
    wav = tmp_path / "en.wav"
    voice._sapi_run("Search the web for the weather in Hyderabad today.", wav, None)
    vm.set_root(REAL_MODEL_ROOT.parent.parent)  # use the cached real model instead of downloading again
    r = c.post("/api/voice/transcribe", files={"file": ("speech.wav", wav.read_bytes(), "audio/wav")}).json()
    assert r["provider"] == "local" and r["language"] == "en"
    words = r["text"].lower()
    assert "weather" in words and "hyderabad" in words
