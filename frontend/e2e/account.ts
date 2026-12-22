import { createHmac } from "node:crypto";

/** Only exists in the in-memory test database, for as long as the browser tests run. */
export const account = {
  username: "browser-test",
  password: "only for browser tests",
  totpSecret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", // pragma: allowlist secret
};

const STEP = 30;
const LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"; // pragma: allowlist secret

/** The code an authenticator app would show. `later` counts in steps of 30 seconds. */
export function code(later = 0): string {
  const bits = [...account.totpSecret]
    .map((letter) => LETTERS.indexOf(letter).toString(2).padStart(5, "0"))
    .join("");
  const key = Buffer.from(bits.match(/.{8}/g)?.map((byte) => Number.parseInt(byte, 2)) ?? []);
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 1000 / STEP) + later));
  const hash = createHmac("sha1", key).update(counter).digest();
  const start = (hash.at(-1) ?? 0) & 15;
  return String((hash.readUInt32BE(start) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}
