import React from "react";
import type { AgentContextReference } from "../agent-context";
import { FileIcon } from "../FileIcon";
import { Chip } from "./primitives";

export type OpenContextFile = (path: string, line?: number, column?: number) => void;

export function ContextChip({
  reference,
  openFile,
  onRemove,
}: {
  reference: AgentContextReference;
  openFile?: OpenContextFile;
  onRemove?: () => void;
}) {
  const { path } = reference;
  const name = reference.kind === "directory" ? reference.label : (path.split("/").at(-1) ?? path);
  const range = reference.kind === "selection" ? reference.range : undefined;
  const lastLine = range && range.endColumn === 1 ? range.endLine - 1 : range?.endLine;
  const lines = range
    ? lastLine === range.startLine
      ? String(range.startLine)
      : `${range.startLine}–${lastLine}`
    : undefined;
  const detail = lines ? `${path}:${lines}` : path;
  const selectionText = reference.kind === "selection" ? reference.text : "";
  const preview = selectionText.slice(0, 400);
  return (
    <Chip
      icon={reference.kind === "directory" ? "folder" : "code"}
      graphic={reference.kind === "file" ? <FileIcon path={path} size={16} /> : undefined}
      label={lines ? `${name} ${lines}` : name}
      title={
        preview
          ? `${detail}\n\n${preview}${selectionText.length > preview.length ? "…" : ""}`
          : detail
      }
      onClick={
        openFile && reference.kind !== "directory"
          ? () => openFile(path, range?.startLine, range?.startColumn)
          : undefined
      }
      onRemove={onRemove}
    />
  );
}
