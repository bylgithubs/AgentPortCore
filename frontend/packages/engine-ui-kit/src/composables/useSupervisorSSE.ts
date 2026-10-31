import { ref, readonly } from "vue";
import type { SupervisorStreamEvent } from "../types/supervisor";

export interface SupervisorStreamOptions {
  baseUrl?: string;
  query: string;
  maxIterations?: number;
  conversationHistory?: unknown[];
  availableAgents?: string[];
  timeoutMs?: number;
}

export function useSupervisorStream(options: SupervisorStreamOptions) {
  const {
    baseUrl = "/v1/supervisor",
    query,
    maxIterations = 5,
    conversationHistory = [],
    availableAgents = [],
    timeoutMs = 300000,
  } = options;

  const events = ref<SupervisorStreamEvent[]>([]);
  const connected = ref(false);
  const error = ref<string | null>(null);
  const latestEvent = ref<SupervisorStreamEvent | null>(null);
  let eventSource: EventSource | null = null;
  let streamAbortController: AbortController | null = null;
  let timeoutTimer: ReturnType<typeof setTimeout> | null = null;

  function pushEvent(evt: SupervisorStreamEvent) {
    events.value.push(evt);
    latestEvent.value = evt;
  }

  async function start() {
    stop();
    events.value = [];
    error.value = null;

    const streamPayload = {
      query,
      max_iterations: maxIterations,
      conversation_history: conversationHistory,
      available_agents: availableAgents,
    };

    try {
      streamAbortController = new AbortController();
      const resp = await fetch(`${baseUrl}/loop/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "text/event-stream" },
        body: JSON.stringify(streamPayload),
        signal: streamAbortController.signal,
      });

      if (!resp.ok || !resp.body) {
        error.value = `HTTP ${resp.status}: ${resp.statusText}`;
        return;
      }

      connected.value = true;

      if (timeoutMs > 0) {
        timeoutTimer = setTimeout(() => {
          stop();
          error.value = `Supervisor stream timeout after ${timeoutMs}ms`;
        }, timeoutMs);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";

        let currentEvent: Partial<SupervisorStreamEvent> | null = null;
        let dataLines: string[] = [];

        for (const line of lines) {
          if (line.startsWith("event:")) {
            const evt = line.slice(6).trim();
            currentEvent = { event: evt as SupervisorStreamEvent["event"] } as Partial<SupervisorStreamEvent>;
          } else if (line.startsWith("data:")) {
            dataLines.push(line.slice(5).trim());
          } else if (line === "") {
            if (dataLines.length && currentEvent !== null) {
              try {
                const parsed = JSON.parse(dataLines.join("\n"));
                pushEvent({
                  run_id: parsed.run_id || "",
                  event: (currentEvent as Partial<SupervisorStreamEvent>).event || "supervisor_iteration",
                  data: parsed.data || parsed,
                  timestamp: parsed.timestamp || Date.now(),
                });
              } catch (e) {
                pushEvent({
                  run_id: "",
                  event: "supervisor_iteration",
                  data: { raw: dataLines.join("\n") },
                  timestamp: Date.now(),
                });
              }
            }
            currentEvent = null;
            dataLines = [];
          }
        }
      }

      connected.value = false;
    } catch (e: unknown) {
      if ((e as Error).name === "AbortError") return;
      error.value = (e as Error).message;
      connected.value = false;
    } finally {
      if (timeoutTimer) clearTimeout(timeoutTimer);
      eventSource = null;
    }
  }

  function stop() {
    if (timeoutTimer) clearTimeout(timeoutTimer);
    timeoutTimer = null;
    if (streamAbortController) {
      streamAbortController.abort();
      streamAbortController = null;
    }
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    connected.value = false;
  }

  return {
    events: readonly(events),
    connected: readonly(connected),
    error: readonly(error),
    latestEvent: readonly(latestEvent),
    start,
    stop,
  };
}
