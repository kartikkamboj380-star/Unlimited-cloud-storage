import { describe, expect, it } from "vitest";
import { fileKind, formatBytes, formatDate } from "./format";

describe("formatBytes", () => {
  it("formats bytes", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1024)).toBe("1.0 KB");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(1024 * 1024 * 1024)).toBe("1.0 GB");
    expect(formatBytes(10 * 1024 * 1024 * 1024)).toBe("10.0 GB");
  });
});

describe("fileKind", () => {
  it("maps mimes to kinds", () => {
    expect(fileKind("image/png")).toBe("image");
    expect(fileKind("video/mp4")).toBe("video");
    expect(fileKind("audio/mpeg")).toBe("audio");
    expect(fileKind("application/pdf")).toBe("pdf");
    expect(fileKind("text/plain")).toBe("text");
    expect(fileKind("application/zip")).toBe("archive");
    expect(fileKind("application/octet-stream")).toBe("other");
  });
});

describe("formatDate", () => {
  it("renders valid dates and dashes for invalid", () => {
    expect(formatDate(null)).toBe("—");
    expect(formatDate("not-a-date")).toBe("—");
    expect(formatDate(new Date(2024, 0, 15).toISOString())).toContain("2024");
  });
});
