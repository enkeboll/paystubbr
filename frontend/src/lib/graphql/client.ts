export interface GraphQLResponse<T> {
	data?: T;
	errors?: Array<{ message: string }>;
}

export async function gqlRequest<T>(
	query: string,
	variables: Record<string, unknown> = {},
	customFetch: typeof fetch = fetch,
	endpoint = '/graphql'
): Promise<T> {
	const res = await customFetch(endpoint, {
		method: 'POST',
		credentials: 'include',
		headers: {
			'content-type': 'application/json'
		},
		body: JSON.stringify({ query, variables })
	});

	if (!res.ok) {
		throw new Error(`GraphQL HTTP ${res.status}`);
	}

	const payload = (await res.json()) as GraphQLResponse<T>;
	if (payload.errors && payload.errors.length > 0) {
		throw new Error(payload.errors.map((e) => e.message).join('; '));
	}
	if (!payload.data) {
		throw new Error('Empty GraphQL response');
	}
	return payload.data;
}

export function formatCents(cents: number, currency = 'USD'): string {
	return new Intl.NumberFormat('en-US', {
		style: 'currency',
		currency,
		minimumFractionDigits: 2,
		maximumFractionDigits: 2
	}).format((cents || 0) / 100);
}

export function formatCompactCents(cents: number, currency = 'USD'): string {
	const isCompact = Math.abs(cents) >= 10_000_00;
	return new Intl.NumberFormat('en-US', {
		style: 'currency',
		currency,
		notation: isCompact ? 'compact' : 'standard',
		minimumFractionDigits: isCompact ? 0 : 2,
		maximumFractionDigits: isCompact ? 1 : 2
	}).format((cents || 0) / 100);
}

export interface LiveStreamEvent {
	event: string;
	payload: Record<string, unknown>;
}

/**
 * Connects to Strawberry GraphQL over `graphql-transport-ws` WebSocket protocol
 * for real-time OCR notifications and Playwright interactive MFA prompts.
 */
export function connectLiveEvents(onEvent: (ev: LiveStreamEvent) => void): () => void {
	if (typeof window === 'undefined') return () => {};

	let closed = false;
	let ws: WebSocket | null = null;
	let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

	const connect = () => {
		if (closed) return;
		const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
		ws = new WebSocket(`${proto}//${window.location.host}/graphql`, 'graphql-transport-ws');

		ws.addEventListener('open', () => {
			ws?.send(JSON.stringify({ type: 'connection_init', payload: {} }));
		});

		ws.addEventListener('message', (msg) => {
			try {
				const frame = JSON.parse(String(msg.data));
				if (frame.type === 'connection_ack') {
					ws?.send(
						JSON.stringify({
							id: 'live-1',
							type: 'subscribe',
							payload: {
								query: 'subscription { liveEvents { event payload } }'
							}
						})
					);
				} else if (frame.type === 'next' && frame.payload?.data?.liveEvents) {
					onEvent(frame.payload.data.liveEvents as LiveStreamEvent);
				}
			} catch {
				// Ignore malformed frames
			}
		});

		ws.addEventListener('close', () => {
			if (!closed) {
				reconnectTimer = setTimeout(connect, 4000);
			}
		});
	};

	connect();

	return () => {
		closed = true;
		if (reconnectTimer) clearTimeout(reconnectTimer);
		ws?.close();
	};
}
