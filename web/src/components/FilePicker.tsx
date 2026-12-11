import { useEffect, useRef, useState } from "react";
import { request } from "../api";

type Entry = { path: string; directory: boolean };
type Props = {
  workspace: string;
  selected: string[];
  setSelected: (names: string[]) => void;
  close: () => void;
  initialPath?: string;
};

export function FilePicker({ workspace, selected, setSelected, close, initialPath = "" }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [directory, setDirectory] = useState("");
  const [query, setQuery] = useState("");
  const [list, setList] = useState<{
    entries: Entry[];
    limited: boolean;
  } | null>(null);
  const [preview, setPreview] = useState<{
    path: string;
    text: string;
    truncated: boolean;
  } | null>(null);
  const [file, setFile] = useState(initialPath);
  const [error, setError] = useState("");
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  useEffect(() => {
    const ctl = new AbortController();
    setList(null);
    setError("");
    const timer = window.setTimeout(
      () => {
        const qs = new URLSearchParams({
          workspace,
          directory: query.trim() ? "" : directory,
          q: query.trim(),
        });
        request<{ entries: Entry[]; limited: boolean }>(
          "/api/workspace/files?" + qs,
          { signal: ctl.signal },
        )
          .then(setList)
          .catch((e) => {
            if (!ctl.signal.aborted) setError(String(e));
          });
      },
      query ? 160 : 0,
    );
    return () => {
      clearTimeout(timer);
      ctl.abort();
    };
  }, [workspace, directory, query]);
  useEffect(() => {
    const ctl = new AbortController();
    setPreview(null);
    if (file)
      request<{ path: string; text: string; truncated: boolean }>(
        "/api/workspace/preview?" +
          new URLSearchParams({ workspace, path: file }),
        { signal: ctl.signal },
      )
        .then(setPreview)
        .catch((e) => {
          if (!ctl.signal.aborted) setError(String(e));
        });
    return () => ctl.abort();
  }, [workspace, file]);
  return (
    <dialog
      ref={dialog}
      className="work-files"
      aria-labelledby="picker-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <header>
        <h2 id="picker-title">选择工作区文件</h2>
        <button type="button" onClick={close}>
          完成选择
        </button>
      </header>
      <input
        aria-label="搜索文件名"
        placeholder="搜索文件名或路径…"
        autoComplete="off"
        value={query}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.preventDefault();
        }}
        onChange={(e) => setQuery(e.target.value)}
      />
      <div className="work-file-location">
        <code>
          {workspace || "."} / {query ? "搜索结果" : directory}
        </code>
        {directory && !query && (
          <button
            type="button"
            onClick={() =>
              setDirectory(directory.split("/").slice(0, -1).join("/"))
            }
          >
            上一级
          </button>
        )}
      </div>
      <div className="work-picker-body">
        <ul>
          {list?.entries.map((entry) => (
            <li key={entry.path}>
              {entry.directory ? (
                <button type="button" onClick={() => setDirectory(entry.path)}>
                  ▸ {entry.path.split("/").at(-1)}/
                </button>
              ) : (
                <>
                  <label>
                    <input
                      type="checkbox"
                      checked={selected.includes(entry.path)}
                      disabled={
                        !selected.includes(entry.path) && selected.length >= 24
                      }
                      onChange={(e) =>
                        setSelected(
                          e.target.checked
                            ? [...selected, entry.path]
                            : selected.filter((p) => p !== entry.path),
                        )
                      }
                    />
                    <span>
                      {query ? entry.path : entry.path.split("/").at(-1)}
                    </span>
                  </label>
                  <button
                    type="button"
                    aria-label={"预览 " + entry.path}
                    onClick={() => setFile(entry.path)}
                  >
                    预览
                  </button>
                </>
              )}
            </li>
          ))}
          {!list?.entries.length && (
            <li>
              {error ? "文件列表不可用" : list ? "没有匹配文件" : "正在读取…"}
            </li>
          )}
          {list?.limited && <li>已显示前 200 项，可缩小搜索范围。</li>}
        </ul>
        {preview && (
          <section aria-label="用户预览">
            <h3>{preview.path}</h3>
            <pre>{preview.text}</pre>
            {preview.truncated && <small>已截断预览</small>}
          </section>
        )}
      </div>
      {error && <p role="alert">{error}</p>}
    </dialog>
  );
}
