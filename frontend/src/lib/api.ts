import type { AppConfig, ConfigEnvelope, HistoryResponse, OverviewResponse, ScheduleItem } from './types';

const TOKEN_KEY = 'wol_token';

export class ApiError extends Error {
	status: number;
	constructor(message: string, status: number) {
		super(message);
		this.status = status;
	}
}

export function getToken(): string {
	try {
		return localStorage.getItem(TOKEN_KEY) || '';
	} catch {
		return '';
	}
}

export function setToken(token: string): void {
	try {
		if (token) localStorage.setItem(TOKEN_KEY, token);
		else localStorage.removeItem(TOKEN_KEY);
	} catch {
		// ignore storage errors
	}
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
	const headers = new Headers(init.headers);
	const token = getToken();
	if (token) headers.set('Authorization', `Bearer ${token}`);
	if (init.body && !headers.has('Content-Type')) {
		headers.set('Content-Type', 'application/json');
	}
	const res = await fetch(path, { ...init, headers });
	if (!res.ok) {
		let msg = `HTTP ${res.status}`;
		try {
			const body = await res.json();
			msg = body.error || body.detail || msg;
		} catch {
			// keep status text
		}
		throw new ApiError(msg, res.status);
	}
	return (await res.json()) as T;
}

export const api = {
	overview: () => request<OverviewResponse>('/api/v1/overview'),
	history: (hours: number) => request<HistoryResponse>(`/api/v1/history?hours=${hours}`),
	wake: (name: string) =>
		request<{ ok: boolean; already_online?: boolean; online_after_s?: number; packets?: number; error?: string }>(
			`/api/v1/hosts/${encodeURIComponent(name)}/wake`,
			{ method: 'POST' }
		),
	power: (name: string, action: 'sleep' | 'reboot' | 'shutdown') =>
		request<{ ok: boolean; output?: string; error?: string }>(
			`/api/v1/hosts/${encodeURIComponent(name)}/${action}`,
			{ method: 'POST' }
		),
	addSchedule: (body: { host: string; action: string; at: string; days: string }) =>
		request<{ ok: boolean; id: number }>('/api/v1/schedules', {
			method: 'POST',
			body: JSON.stringify(body)
		}),
	toggleSchedule: (id: number) =>
		request<{ ok: boolean; schedule: ScheduleItem }>(`/api/v1/schedules/${id}/toggle`, {
			method: 'POST'
		}),
	deleteSchedule: (id: number) =>
		request<{ ok: boolean }>(`/api/v1/schedules/${id}`, { method: 'DELETE' }),
	getConfig: () => request<ConfigEnvelope>('/api/v1/config'),
	saveConfig: (config: AppConfig) =>
		request<ConfigEnvelope & { ok: boolean }>('/api/v1/config', {
			method: 'PUT',
			body: JSON.stringify({ config })
		})
};
