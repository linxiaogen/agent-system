import { useRef, useState } from "react";
import { ChatMaterialsBar, uploadAttachments } from "./ChatMaterials";
import { AttachmentChips, SendButton, sendOnEnter } from "./ChatControls";

interface Props {
  runId: string;
  workspace?: string;
  onSend: (text: string, ids?: string[]) => Promise<boolean>;
  collapsible: boolean;
}

export function ContinueBox({ runId, workspace, onSend, collapsible }: Props) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);

  const submit = async () => {
    if ((!text.trim() && !files.length) || sending) return;
    setSending(true);
    setError("");
    try {
      const ids = await uploadAttachments(workspace ?? "", files);
      if (await onSend(text.trim() || "请分析附件。", ids)) { setText(""); setFiles([]); }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setSending(false);
    }
  };

  const form = <form className={workspace === undefined ? "chat-composer chat-reply chat-reply-plain" : "chat-composer chat-reply"}
      onSubmit={(event) => {
        event.preventDefault();
        if (event.currentTarget.querySelector("dialog[open]")) return;
        void submit();
      }}
    >
      <AttachmentChips files={files} busy={sending} remove={index => setFiles(list => list.filter((_, i) => i !== index))}/>
      <textarea
        ref={input}
        aria-label="追问内容"
        value={text}
        onChange={(event) => setText(event.target.value)}
        readOnly={sending} name="message" autoComplete="off" onKeyDown={sendOnEnter}
        rows={1} placeholder="继续聊聊，或问个后续问题…" className="chat-input"
      />

      {error && <p className="chat-error" role="alert">{error}</p>}
      <div className="chat-toolbar">
        {workspace !== undefined && <ChatMaterialsBar workspace={workspace} runId={runId} files={files} change={setFiles} disabled={sending}/>}
        <SendButton ready={Boolean(text.trim() || files.length)} busy={sending}/>
      </div>
    </form>;
  if (!collapsible) return <div className="chat-dock chat-reply-dock">{form}</div>;
  return <details className="replay-followup" onToggle={event => {
    if (event.currentTarget.open) input.current?.focus({ preventScroll: true });
  }}>
    <summary>继续追问{(text.trim() || files.length > 0) && <small>有草稿</small>}</summary>
    <div className="chat-dock">{form}</div>
  </details>;
}
