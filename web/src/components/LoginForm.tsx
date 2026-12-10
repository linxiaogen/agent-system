import { useState } from "react";

interface Props {
  onLogin: (password: string) => Promise<void>;
}

export function LoginForm({ onLogin }: Props) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  return (
    <form
      className="flex items-center gap-2"
      onSubmit={async (event) => {
        event.preventDefault();
        if (!password || busy) return;
        setBusy(true);
        setError(null);
        try {
          await onLogin(password);
          setPassword("");
        } catch (cause) {
          setError(cause instanceof Error ? cause.message : String(cause));
        } finally {
          setBusy(false);
        }
      }}
    >
      <input
        type="password"
        name="password"
        aria-label="工作台登录口令"
        value={password}
        onChange={(event) => setPassword(event.target.value)}
        placeholder="口令"
        autoComplete="current-password"
        className="w-[150px] rounded-md border border-line bg-bg px-2.5 py-1 text-[12px] outline-none transition-colors focus:border-accent/60"
      />
      <button
        type="submit"
        disabled={busy}
        className="rounded-md bg-accent px-3 py-1 text-[12px] text-bg disabled:opacity-50"
      >
        登录
      </button>
      {error && <span className="text-[11.5px] text-err">{error}</span>}
    </form>
  );
}
