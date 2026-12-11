import type { KeyboardEvent } from "react";
import "./chat-composer.css";

const paths = {
  attach: "m20 11-8.5 8.5a5.3 5.3 0 0 1-7.5-7.5l9-9a3.5 3.5 0 0 1 5 5l-9.3 9.3a1.7 1.7 0 0 1-2.4-2.4l8.4-8.4",
  book: "M3 4.5c3-1.1 6.2-.6 9 1.5 2.8-2.1 6-2.6 9-1.5v14c-3-1.1-6.2-.6-9 1.5-2.8-2.1-6-2.6-9-1.5z M12 6v14",
  folder: "M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z",
  down: "m6 9 6 6 6-6",
  send: "M12 19V5m-7 7 7-7 7 7",
};

export function ChatIcon({name}: {name: keyof typeof paths}) {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name]}/></svg>;
}

export function sendOnEnter(event: KeyboardEvent<HTMLTextAreaElement>) {
  if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  event.currentTarget.form?.requestSubmit();
}

export function SendButton({busy, ready}: {busy: boolean; ready: boolean}) {
  return <button type="submit" className="chat-send" disabled={busy || !ready}
    aria-label={busy ? "发送中" : "发送消息"} title="发送消息（Enter 发送，Shift+Enter 换行）">
    {busy ? "…" : <ChatIcon name="send"/>}
  </button>;
}

export function AttachmentChips({files, remove, busy}: {files: File[]; remove: (index: number) => void; busy: boolean}) {
  if (!files.length) return null;
  return <div className="chat-chips">{files.map((file, index) =>
    <button type="button" key={index} disabled={busy} aria-label={"移除附件 "+file.name}
      onClick={() => remove(index)}><ChatIcon name="attach"/><span>{file.name}</span> ×</button>)}</div>;
}
