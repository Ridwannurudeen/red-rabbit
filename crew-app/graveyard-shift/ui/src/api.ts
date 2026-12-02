// The one place that talks to the app's own tools. Only read-only tools are called from the page.
// The page never calls run_nightly: starting a drill stays an approved action in chat or the cron.
import { useAppApi } from "@kirocrew/app-sdk";

export type Night = {
  night: string;
  status: string;
  commit?: string;
  got_through?: number;
  fell_asleep?: number;
  credits_used?: boolean;
  category?: string;
};

type ToolResult = { content?: { type: string; text?: string }[]; isError?: boolean };

const READ_ONLY = ["latest_report", "list_nights", "get_night"] as const;
type ReadOnlyTool = (typeof READ_ONLY)[number];

export function useShiftTools() {
  const api = useAppApi() as unknown as {
    callTool: (server: string, tool: string, args: Record<string, unknown>) => Promise<ToolResult>;
  };

  async function read(tool: ReadOnlyTool, args: Record<string, unknown> = {}): Promise<string> {
    if (!READ_ONLY.includes(tool)) throw new Error("tool not allowed from the page");
    const res = await api.callTool("graveyard-shift", tool, args);
    const text = (res.content ?? []).map((c) => c.text ?? "").join("\n");
    if (res.isError) throw new Error(text || "tool error");
    return text;
  }

  return {
    latestReport: () => read("latest_report"),
    listNights: async (): Promise<Night[]> => JSON.parse(await read("list_nights")),
    getNight: (night: string) => read("get_night", { night }),
  };
}
