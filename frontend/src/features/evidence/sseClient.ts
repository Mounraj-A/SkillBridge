import { API_BASE_URL, issueEvidenceSseTicket } from "./api";
import { EvidenceStatusEventPayload, SSETicketResponse } from "./types";

export interface EventSourceLike {
  addEventListener: (type: string, listener: (ev: MessageEvent<string>) => void) => void;
  removeEventListener?: (type: string, listener: (ev: MessageEvent<string>) => void) => void;
  close: () => void;
  onerror: ((ev: Event) => void) | null;
  onopen?: ((ev: Event) => void) | null;
}

export interface EvidenceSseOptions {
  baseUrl?: string;
  issueTicket?: () => Promise<SSETicketResponse>;
  createEventSource?: (url: string) => EventSourceLike;
  maxLifetimeMs?: number;
  maxSseFailuresBeforePolling?: number;
  pollIntervalMs?: number;
  onStatusEvent: (event: EvidenceStatusEventPayload) => void;
  onConnected?: () => void;
  onFallbackPollingChange?: (pollingActive: boolean) => void;
  onPollTick?: () => Promise<void> | void;
  onAuthError?: () => void;
}

export class EvidenceSseClient {
  private readonly options: EvidenceSseOptions;
  private running = false;
  private source: EventSourceLike | null = null;
  private reconnectTimer: number | null = null;
  private lifetimeTimer: number | null = null;
  private pollTimer: number | null = null;
  private consecutiveFailures = 0;
  private pollingActive = false;
  private pollIntervalMs: number;

  constructor(options: EvidenceSseOptions) {
    this.options = options;
    this.pollIntervalMs = options.pollIntervalMs ?? 5000;
  }

  setPollIntervalMs(nextIntervalMs: number): void {
    this.pollIntervalMs = nextIntervalMs;
    if (this.pollingActive) {
      if (this.pollTimer !== null) {
        window.clearInterval(this.pollTimer);
      }
      this.pollTimer = window.setInterval(() => {
        if (this.running && !this.isOffline()) {
          void this.options.onPollTick?.();
        }
      }, this.pollIntervalMs);
    }
  }

  private readonly handleOnline = () => {
    if (!this.running) return;
    this.consecutiveFailures = 0;
    void this.connect();
  };

  private readonly handleOffline = () => {
    this.clearTimers();
    this.closeSource();
    this.setPolling(false);
  };

  private isOffline(): boolean {
    return typeof navigator !== "undefined" && navigator.onLine === false;
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    this.consecutiveFailures = 0;
    if (typeof window !== "undefined") {
      window.addEventListener("online", this.handleOnline);
      window.addEventListener("offline", this.handleOffline);
    }
    if (!this.isOffline()) {
      void this.connect();
    }
  }

  stop(): void {
    this.running = false;
    if (typeof window !== "undefined") {
      window.removeEventListener("online", this.handleOnline);
      window.removeEventListener("offline", this.handleOffline);
    }
    this.clearTimers();
    this.closeSource();
    this.setPolling(false);
  }

  private clearTimers(): void {
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.lifetimeTimer !== null) {
      window.clearTimeout(this.lifetimeTimer);
      this.lifetimeTimer = null;
    }
    if (this.pollTimer !== null) {
      window.clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private closeSource(): void {
    if (this.source) {
      try {
        this.source.onerror = null;
        this.source.close();
      } catch {
        // Ignore close errors
      }
      this.source = null;
    }
  }

  private setPolling(active: boolean): void {
    if (this.pollingActive === active) return;
    this.pollingActive = active;
    this.options.onFallbackPollingChange?.(active);
    if (active) {
      if (this.pollTimer !== null) {
        window.clearInterval(this.pollTimer);
      }
      const interval = this.pollIntervalMs;
      void this.options.onPollTick?.();
      this.pollTimer = window.setInterval(() => {
        if (this.running && !this.isOffline()) {
          void this.options.onPollTick?.();
        }
      }, interval);
    } else if (this.pollTimer !== null) {
      window.clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private scheduleReconnect(immediate = false): void {
    if (!this.running || this.isOffline()) return;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
    }
    const maxFails = this.options.maxSseFailuresBeforePolling ?? 2;
    if (this.consecutiveFailures >= maxFails) {
      this.setPolling(true);
    }
    const baseMs = immediate ? 50 : Math.min(30_000, 1000 * 2 ** Math.min(this.consecutiveFailures, 5));
    const jitter = immediate ? 0 : Math.round(Math.random() * 400);
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      if (this.running) {
        void this.connect();
      }
    }, baseMs + jitter);
  }

  private async connect(): Promise<void> {
    if (!this.running || this.isOffline()) return;
    this.closeSource();
    if (this.lifetimeTimer !== null) {
      window.clearTimeout(this.lifetimeTimer);
      this.lifetimeTimer = null;
    }

    const factory =
      this.options.createEventSource ??
      (typeof EventSource !== "undefined" ? (url: string) => new EventSource(url) : null);

    if (!factory) {
      this.setPolling(true);
      return;
    }

    let ticketResp: SSETicketResponse;
    try {
      const issueFn = this.options.issueTicket ?? (() => issueEvidenceSseTicket());
      ticketResp = await issueFn();
    } catch (err) {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 401) {
        this.options.onAuthError?.();
        this.stop();
        return;
      }
      this.consecutiveFailures += 1;
      this.scheduleReconnect(false);
      return;
    }

    if (!this.running) return;

    const base = (this.options.baseUrl ?? API_BASE_URL).replace(/\/$/, "");
    const streamUrl = `${base}/evidence/events?ticket=${encodeURIComponent(ticketResp.ticket)}`;
    const es = factory(streamUrl);
    this.source = es;

    es.addEventListener("connected", () => {
      this.consecutiveFailures = 0;
      this.setPolling(false);
      this.options.onConnected?.();
    });

    es.addEventListener("evidence_status", (ev: MessageEvent<string>) => {
      try {
        const payload = JSON.parse(ev.data) as EvidenceStatusEventPayload;
        if (typeof payload?.evidence_id === "number" && typeof payload?.status === "string") {
          this.consecutiveFailures = 0;
          this.setPolling(false);
          this.options.onStatusEvent(payload);
        }
      } catch {
        // Ignore malformed frame
      }
    });

    es.addEventListener("reconnect", () => {
      if (!this.running) return;
      this.closeSource();
      this.consecutiveFailures = 0;
      this.scheduleReconnect(true);
    });

    es.onerror = () => {
      if (!this.running) return;
      this.closeSource();
      this.consecutiveFailures += 1;
      this.scheduleReconnect(false);
    };

    const maxLifetimeMs = this.options.maxLifetimeMs ?? 290_000;
    this.lifetimeTimer = window.setTimeout(() => {
      this.lifetimeTimer = null;
      if (!this.running) return;
      this.closeSource();
      this.consecutiveFailures = 0;
      this.scheduleReconnect(true);
    }, maxLifetimeMs);
  }
}
