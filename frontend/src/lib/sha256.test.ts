import { describe, expect, it } from "vitest";
import { Sha256, sha256OfFile } from "./sha256";

function hex(bytes: Uint8Array): string {
  return Array.from(bytes)
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

describe("Sha256", () => {
  it("matches the FIPS 180-4 vectors", () => {
    const empty = new Sha256().digest();
    expect(hex(empty)).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");

    const abc = new Sha256().update(new TextEncoder().encode("abc")).digest();
    expect(hex(abc)).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");

    const long = new Sha256()
      .update(new TextEncoder().encode("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"))
      .digest();
    expect(hex(long)).toBe("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
  });

  it("is independent of the chunk size", () => {
    const data = new Uint8Array(300_000);
    for (let i = 0; i < data.length; i += 1) data[i] = (i * 7 + 13) & 0xff;

    const oneShot = hex(new Sha256().update(data).digest());
    const chunked = new Sha256();
    for (let offset = 0; offset < data.length; offset += 4093) {
      chunked.update(data.subarray(offset, Math.min(offset + 4093, data.length)));
    }
    expect(hex(chunked.digest())).toBe(oneShot);
  });

  it("hashes a large buffer correctly", () => {
    const data = new Uint8Array(1_000_000).fill(0x61);
    const digest = hex(new Sha256().update(data).digest());
    expect(digest).toBe("cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0");
  });
});

describe("sha256OfFile", () => {
  it("hashes a File without loading it completely", async () => {
    const bytes = new Uint8Array(200_000);
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = (i * 31 + 7) & 0xff;
    const file = new File([bytes], "blob.bin");
    const expected = hex(new Sha256().update(bytes).digest());
    await expect(sha256OfFile(file)).resolves.toBe(expected);
  });
});
