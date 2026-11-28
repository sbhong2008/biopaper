// 처음 한 번: 설정 파일(docs/settings.enc) 생성 + 해독 키를 GitHub Secret SETTINGS_KEY로 등록
// 사용: node setup_settings.mjs          → .env 의 기존 보안코드(BIOPAPER_CODE) 그대로 사용 (없으면 숫자 4자리 새로 생성)
//       node setup_settings.mjs 1234     → 지정한 코드(4자 이상)로 바꿔서 사용
//       (config.json = 초기 키워드)
import { readFileSync, writeFileSync, existsSync } from "fs";
const argCode = process.argv.slice(2).find(a => !a.startsWith("--"));
import { execFileSync } from "child_process";
const { subtle } = crypto;
if (existsSync("docs/settings.enc") && !process.argv.includes("--force")) {
  console.error("docs/settings.enc 가 이미 있습니다. 다시 만들려면 --force (대시보드에서 바꾼 설정은 사라짐)"); process.exit(1);
}
const envText = existsSync(".env") ? readFileSync(".env", "utf8") : "";
const env = Object.fromEntries(envText.split("\n").filter(l => l.includes("=") && !l.trim().startsWith("#"))
  .map(l => { const i = l.indexOf("="); return [l.slice(0, i).trim(), l.slice(i + 1).trim()]; }));
if (argCode && argCode.length < 4) { console.error("보안코드는 4자 이상으로 넣어 주세요"); process.exit(1); }
const code = argCode || env.BIOPAPER_CODE || String(crypto.getRandomValues(new Uint32Array(1))[0] % 10000).padStart(4, "0");
const lines = envText.split("\n").filter(l => l.trim() && !l.startsWith("BIOPAPER_CODE="));
writeFileSync(".env", [...lines, `BIOPAPER_CODE=${code}`].join("\n") + "\n");
const settings = {
  config: JSON.parse(readFileSync("config.json", "utf8")),
  delivery: { mode: "daily", hour: 8, days: [0, 1, 2, 3, 4, 5, 6], send_empty: true, email_on: true, mail_to: [],
              telegram_on: true, abstract: false, max_items: 30 },
  github_token: ""
};
const b64 = u => Buffer.from(u).toString("base64");
const rnd = n => crypto.getRandomValues(new Uint8Array(n));
const K = rnd(32), ITER = 1000000, salt = rnd(16), wiv = rnd(12), iv = rnd(12);
const base = await subtle.importKey("raw", new TextEncoder().encode(code), "PBKDF2", false, ["deriveKey"]);
const pk = await subtle.deriveKey({ name: "PBKDF2", salt, iterations: ITER, hash: "SHA-256" }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt"]);
const dk = await subtle.importKey("raw", K, "AES-GCM", false, ["encrypt"]);
const wrap = { iter: ITER, salt: b64(salt), iv: b64(wiv), ct: b64(new Uint8Array(await subtle.encrypt({ name: "AES-GCM", iv: wiv }, pk, K))) };
const ct = b64(new Uint8Array(await subtle.encrypt({ name: "AES-GCM", iv }, dk, new TextEncoder().encode(JSON.stringify(settings)))));
writeFileSync("docs/settings.enc", JSON.stringify({ v: 2, wrap, iv: b64(iv), ct }));
console.log("docs/settings.enc 생성 완료");
if (process.argv.includes("--no-secret")) { console.log("(시험) 키:", b64(K)); process.exit(0); }
execFileSync("gh", ["secret", "set", "SETTINGS_KEY"], { input: b64(K), stdio: ["pipe", "inherit", "inherit"] });
console.log("완료 — Secret SETTINGS_KEY 등록됨");
if (code !== env.BIOPAPER_CODE) console.log(`\n🔒 새 대시보드 보안코드: ${code}   (받는 분께 전달, .env 에도 저장됨)`);
else console.log("🔒 대시보드 보안코드는 기존 그대로입니다.");
