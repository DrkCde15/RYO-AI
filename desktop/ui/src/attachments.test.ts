import { describe, expect, it } from "vitest";
import {
  ALLOWED_EXTENSIONS,
  FILE_INPUT_ACCEPT,
  IMAGE_EXTENSIONS,
  MAX_ATTACHMENT_BYTES,
  MAX_ATTACHMENTS,
  attachmentExtension,
  attachmentKind,
  formatFileSize,
  validateAttachmentFile,
} from "./attachments";

describe("attachments", () => {
  it("classifica extensões suportadas sem diferenciar maiúsculas", () => {
    expect(attachmentExtension("Relatório.PDF")).toBe(".pdf");
    expect(attachmentExtension("sem_extensao")).toBe("");
    expect(attachmentKind("foto.PNG")).toBe("image");
    expect(attachmentKind("planilha.csv")).toBe("document");
    expect(attachmentKind("audio.mp3")).toBeNull();
    expect(IMAGE_EXTENSIONS).toContain("webp");
    expect(ALLOWED_EXTENSIONS).toContain("pdf");
  });

  it("valida quantidade, formato, arquivo vazio e tamanho máximo", () => {
    expect(validateAttachmentFile({ name: "nota.txt", size: 10 }, 0)).toBeNull();
    expect(
      validateAttachmentFile({ name: "foto.png", size: MAX_ATTACHMENT_BYTES }, 0),
    ).toBeNull();
    expect(validateAttachmentFile({ name: "nota.txt", size: 10 }, MAX_ATTACHMENTS)).toContain(
      "Limite",
    );
    expect(validateAttachmentFile({ name: "script.exe", size: 10 }, 0)).toContain(
      "Formato não suportado",
    );
    expect(validateAttachmentFile({ name: "vazio.txt", size: 0 }, 0)).toBe(
      "Arquivo vazio.",
    );
    expect(
      validateAttachmentFile(
        { name: "enorme.txt", size: MAX_ATTACHMENT_BYTES + 1 },
        0,
      ),
    ).toContain("20 MB");
  });

  it("expõe accept de imagens e documentos e tamanhos legíveis", () => {
    expect(FILE_INPUT_ACCEPT).toContain("image/*");
    expect(FILE_INPUT_ACCEPT).toContain(".pdf");
    expect(FILE_INPUT_ACCEPT).toContain(".png");
    expect(formatFileSize(512)).toBe("512 B");
    expect(formatFileSize(2048)).toBe("2.0 KB");
    expect(formatFileSize(20 * 1024 * 1024)).toBe("20.0 MB");
  });
});
