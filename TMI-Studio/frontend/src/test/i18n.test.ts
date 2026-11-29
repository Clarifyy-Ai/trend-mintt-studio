import { describe, expect, it } from "vitest";
import en from "../i18n/en.json";
import te from "../i18n/te.json";

type Tree = { [k: string]: string | Tree };
function flatten(obj: Tree, prefix = ""): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(obj)) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (typeof v === "string") out[key] = v;
    else Object.assign(out, flatten(v, key));
  }
  return out;
}
const E = flatten(en as Tree);
const T = flatten(te as Tree);
const vars = (s: string) => (s.match(/\{\{\s*\w+\s*\}\}/g) ?? []).map((v) => v.replace(/\s/g, "")).sort();

describe("i18n parity", () => {
  it("every en key exists in te", () => {
    expect(Object.keys(E).filter((k) => !(k in T))).toEqual([]);
  });
  it("te has no extra keys", () => {
    expect(Object.keys(T).filter((k) => !(k in E))).toEqual([]);
  });
  it("no te string is empty and interpolation variables match", () => {
    for (const k of Object.keys(E)) {
      expect(T[k]!.trim(), k).not.toBe("");
      expect(vars(T[k]!), k).toEqual(vars(E[k]!));
    }
  });
  it("te strings are actually Telugu (not copied English) for most keys", () => {
    const telugu = Object.values(T).filter((s) => /[ఀ-౿]/.test(s)).length;
    expect(telugu / Object.keys(T).length).toBeGreaterThan(0.9);
  });
});
