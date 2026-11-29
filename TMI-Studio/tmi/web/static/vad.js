/* Energy-based voice activity detection (no libraries). Pure logic so it can be unit-tested in node.
   push(rms, tMs) per audio frame -> "start" | "end" | "discard" | null.
   - adaptive noise floor (EMA of quiet frames); speech when rms > max(minRms, noise * ratio)
   - "start" after minSpeechMs of speech; "end" after silenceMs of quiet (default 1.2 s)
   - a blip shorter than minSpeechMs is ignored; an utterance hits "end" at maxUtterMs
   - boost (e.g. 2.5 while the assistant is speaking) raises the bar so its own voice is not barge-in */
(function (root) {
  class VadSegmenter {
    constructor(o) {
      o = o || {};
      this.ratio = o.ratio || 3.0;
      this.minRms = o.minRms || 0.012;
      this.minSpeechMs = o.minSpeechMs || 250;
      this.silenceMs = o.silenceMs || 1200;
      this.maxUtterMs = o.maxUtterMs || 30000;
      this.noise = o.noise || 0.005;
      this.boost = 1;
      this.reset();
    }
    reset() { this.state = "idle"; this.speechSince = null; this.lastVoice = null; this.startedAt = null; }
    threshold() { return Math.max(this.minRms, this.noise * this.ratio) * this.boost; }
    push(rms, t) {
      const loud = rms > this.threshold();
      if (!loud && this.state !== "speaking") this.noise = this.noise * 0.95 + Math.min(rms, this.minRms) * 0.05;
      if (this.state === "idle") {
        if (loud) { this.state = "maybe"; this.speechSince = t; this.lastVoice = t; }
        return null;
      }
      if (this.state === "maybe") {
        if (loud) {
          this.lastVoice = t;
          if (t - this.speechSince >= this.minSpeechMs) { this.state = "speaking"; this.startedAt = this.speechSince; return "start"; }
          return null;
        }
        if (t - this.lastVoice > 200) { this.reset(); return "discard"; }
        return null;
      }
      // speaking
      if (loud) this.lastVoice = t;
      if (t - this.lastVoice >= this.silenceMs || t - this.startedAt >= this.maxUtterMs) { this.reset(); return "end"; }
      return null;
    }
    forceStart(t) { this.state = "speaking"; this.speechSince = this.startedAt = this.lastVoice = t; this.forced = true; }
    forceEnd() { const was = this.state === "speaking"; this.reset(); this.forced = false; return was ? "end" : null; }
  }
  function rmsOf(buf) { let s = 0; for (let i = 0; i < buf.length; i++) s += buf[i] * buf[i]; return Math.sqrt(s / (buf.length || 1)); }
  // Float32 mono at inRate -> 16 kHz 16-bit PCM WAV bytes
  function encodeWav(chunks, inRate, outRate) {
    outRate = outRate || 16000;
    let total = 0; chunks.forEach((c) => (total += c.length));
    const all = new Float32Array(total); let off = 0; chunks.forEach((c) => { all.set(c, off); off += c.length; });
    const step = inRate / outRate, n = Math.floor(total / step);
    const buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
    const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    w(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); w(8, "WAVE"); w(12, "fmt "); v.setUint32(16, 16, true);
    v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, outRate, true); v.setUint32(28, outRate * 2, true);
    v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, "data"); v.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) {
      const a = Math.floor(i * step), b = Math.min(total, Math.floor((i + 1) * step));
      let s = 0; for (let j = a; j < b; j++) s += all[j]; s = b > a ? s / (b - a) : all[a] || 0;
      s = Math.max(-1, Math.min(1, s)); v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Uint8Array(buf);
  }
  const api = { VadSegmenter, rmsOf, encodeWav };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.TMIVad = api;
})(typeof window !== "undefined" ? window : globalThis);
