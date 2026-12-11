import { useEffect, useId, useState } from "react";
import type { RefObject } from "react";
import { request } from "../api";
import { sendOnEnter } from "./ChatControls";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onFile: (file: string) => void;
  workspace: string;
  mentions: boolean;
  busy: boolean;
  area: RefObject<HTMLTextAreaElement | null>;
  className: string;
}

export function TaskField({
  value,
  onChange,
  onFile,
  workspace,
  mentions,
  busy,
  area,
  className,
}: Props) {
  const [range, setRange] = useState<{ start: number; end: number } | null>(
    null,
  );
  const [files, setFiles] = useState<string[]>([]);
  const [status, setStatus] = useState("");
  const [active, setActive] = useState(0);
  const listId = useId();
  const query =
    mentions && range ? value.slice(range.start + 1, range.end) : null;

  useEffect(() => {
    if (query === null) return;
    const controller = new AbortController();
    setFiles([]);
    setActive(0);
    setStatus("正在查找文件…");
    const timer = window.setTimeout(async () => {
      try {
        const params = new URLSearchParams({ workspace, q: query });
        const data = await request<{
          entries: { path: string; directory: boolean }[];
        }>("/api/workspace/files?" + params, { signal: controller.signal });
        if (controller.signal.aborted) return;
        const found = data.entries
          .filter((entry) => !entry.directory)
          .slice(0, 8)
          .map((entry) => entry.path);
        setFiles(found);
        setStatus(found.length ? "" : "没有匹配文件");
      } catch (cause) {
        if (!controller.signal.aborted) setStatus(String(cause));
      }
    }, 100);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, workspace]);

  function pick(file: string) {
    if (!range) return;
    const prefix = value.slice(0, range.start) + "@" + file + " ";
    onChange(prefix + value.slice(range.end));
    onFile(file);
    setRange(null);
    requestAnimationFrame(() => {
      area.current?.focus();
      area.current?.setSelectionRange(prefix.length, prefix.length);
    });
  }

  return (
    <div className="work-task-field">
      <textarea
        ref={area}
        rows={1}
        value={value}
        className={className}
        name="task"
        readOnly={busy}
        autoComplete="off"
        aria-label="任务"
        aria-controls={query === null ? undefined : listId}
        aria-activedescendant={
          query !== null && files.length ? listId + active : undefined
        }
        placeholder={
          mentions
            ? "输入消息，或用 @ 引用工作区文件…"
            : "说说你想完成的任务…"
        }
        onBlur={() => setRange(null)}
        onClick={() => setRange(null)}
        onChange={(event) => {
          const input = event.target;
          onChange(input.value);
          setFiles([]);
          const end = input.selectionStart;
          const match = /(?:^|[\s\p{Script=Han}，。；：（(])@([^\s@]*)$/u.exec(
            input.value.slice(0, end),
          );
          setRange(
            mentions && match
              ? { start: end - match[1]!.length - 1, end }
              : null,
          );
        }}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing || event.keyCode === 229) return;
          if (query === null) { sendOnEnter(event); return; }
          if (event.key === "Enter" && event.shiftKey) { setRange(null); return; }
          if (event.key === "Escape") {
            event.stopPropagation();
            setRange(null);
          } else if (
            files.length &&
            ["ArrowDown", "ArrowUp", "Enter"].includes(event.key)
          ) {
            event.preventDefault();
            if (event.key === "Enter") pick(files[active]!);
            else
              setActive(
                (active + (event.key === "ArrowDown" ? 1 : files.length - 1)) %
                  files.length,
              );
          } else if (
            ["ArrowLeft", "ArrowRight", "Home", "End", "Tab"].includes(
              event.key,
            )
          )
            setRange(null);
        }}
      />
      {query !== null && (
        <div className="work-mentions">
          <div role="listbox" aria-label="匹配的工作区文件" id={listId}>
            {files.map((file, i) => (
              <button
                type="button"
                role="option"
                aria-selected={i === active}
                id={listId + i}
                key={file}
                tabIndex={-1}
                onPointerDown={(e) => e.preventDefault()}
                onClick={() => pick(file)}
              >
                {file}
              </button>
            ))}
          </div>
          {status && <p role="status">{status}</p>}
        </div>
      )}
    </div>
  );
}
