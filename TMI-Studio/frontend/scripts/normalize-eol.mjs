// The server test compares the served /app/ page with Path.read_text() (universal newlines),
// so the built index.html must use LF only.
import { readFileSync, writeFileSync } from "node:fs";
for (const f of process.argv.slice(2)) writeFileSync(f, readFileSync(f, "utf8").replace(/\r\n?/g, "\n"));
