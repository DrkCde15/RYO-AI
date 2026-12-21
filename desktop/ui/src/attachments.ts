export type AttachmentKind = "document" | "image";

export const MAX_ATTACHMENTS = 6;
export const MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024;

export const IMAGE_EXTENSIONS = [
  "png",
  "jpg",
  "jpeg",
  "webp",
  "gif",
  "bmp",
];

export const DOCUMENT_EXTENSIONS = [
  "pdf",
  "docx",
  "pptx",
  "txt",
  "md",
  "csv",
  "json",
  "log",
  "yaml",
  "yml",
  "xml",
  "html",
  "css",
  "js",
  "jsx",
  "ts",
  "tsx",
  "py",
  "java",
  "go",
  "rs",
  "c",
  "cpp",
  "h",
  "sh",
  "sql",
];

export const ALLOWED_EXTENSIONS = [...IMAGE_EXTENSIONS, ...DOCUMENT_EXTENSIONS];

export const FILE_INPUT_ACCEPT = [
  "image/*",
  ...ALLOWED_EXTENSIONS.map((ext) => `.${ext}`),
].join(",");

export interface AttachmentLike {
  name: string;
  size: number;
}

export function attachmentExtension(name: string): string {
  const lower = name.toLowerCase();
  const dot = lower.lastIndexOf(".");
  return dot >= 0 ? lower.slice(dot) : "";
}

export function attachmentKind(name: string): AttachmentKind | null {
  const ext = attachmentExtension(name).slice(1);
  if (IMAGE_EXTENSIONS.includes(ext)) return "image";
  if (DOCUMENT_EXTENSIONS.includes(ext)) return "document";
  return null;
}

export function validateAttachmentFile(
  file: AttachmentLike,
  existingCount: number,
): string | null {
  if (existingCount >= MAX_ATTACHMENTS) {
    return `Limite de ${MAX_ATTACHMENTS} anexos por mensagem.`;
  }
  if (!file.name.trim()) return "Arquivo sem nome.";
  if (!attachmentKind(file.name)) {
    return `Formato não suportado: ${file.name}`;
  }
  if (file.size <= 0) return "Arquivo vazio.";
  if (file.size > MAX_ATTACHMENT_BYTES) {
    return "Arquivo excede o limite de 20 MB.";
  }
  return null;
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
