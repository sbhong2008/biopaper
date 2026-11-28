// config.json → docs/config.enc (보안코드로 AES-GCM 암호화, 대시보드에서 해독)
// 사용: node encrypt.mjs        (.env 의 BIOPAPER_CODE 사용)
import { readFileSync, writeFileSync, existsSync } from "fs";
const { subtle, getRandomValues } = globalThis.crypto;
const env = existsSync(".env") ? Object.fromEntries(readFileSync(".env", "utf8").split("\n")
  .filter(l => l.includes("=") && !l.trim().startsWith("#")).map(l => { const i = l.indexOf("="); return [l.slice(0, i).trim(), l.slice(i + 1).trim()]; })) : {};
const code = process.env.BIOPAPER_CODE || env.BIOPAPER_CODE;
if (!code) { console.error(".env 에 BIOPAPER_CODE=보안코드 를 넣어 주세요"); process.exit(1); }
const ITER = 300000;
const salt = getRandomValues.call(crypto, new Uint8Array(16)), iv = getRandomValues.call(crypto, new Uint8Array(12));
const base = await subtle.importKey("raw", new TextEncoder().encode(code), "PBKDF2", false, ["deriveKey"]);
const k = await subtle.deriveKey({ name: "PBKDF2", salt, iterations: ITER, hash: "SHA-256" }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt"]);
const ct = await subtle.encrypt({ name: "AES-GCM", iv }, k, new TextEncoder().encode(readFileSync("config.json", "utf8")));
const b64 = u => Buffer.from(u).toString("base64");
writeFileSync("docs/config.enc", JSON.stringify({ v: 1, iter: ITER, salt: b64(salt), iv: b64(iv), ct: b64(new Uint8Array(ct)) }));
console.log("docs/config.enc 생성 완료");
