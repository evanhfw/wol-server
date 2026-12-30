export type Variant = 'a' | 'b' | 'c';
export type Mode = 'dark' | 'light';
export type TabId = 'control' | 'network' | 'node' | 'auto' | 'settings';

export interface AlertItem {
	key: string;
	level: 'error' | 'warning';
	since?: number;
	text: string;
}

export interface HostMetrics {
	hostname?: string;
	os?: string;
	uptime_s?: number;
	cpu_pct?: number;
	cores?: number;
	load?: number[];
	mem_total_mb?: number;
	mem_avail_mb?: number;
	mem_used_mb?: number;
	mem_used_pct?: number;
	disk_total_gb?: number;
	disk_free_gb?: number;
	disk_used_pct?: number;
	temp_c?: number;
	top?: { cpu: number; name: string }[];
}

export interface HostStatus {
	name: string;
	label: string;
	ip: string;
	mac: string;
	online: boolean;
	rtt: number | null;
	rtt_tail?: (number | null)[];
	uptime24?: number | null;
	bars24?: (number | null)[];
	probe?: string;
	allow_power?: boolean;
	ssh_ok?: boolean;
	ssh_error?: string;
	metrics_ts?: number;
	metrics?: HostMetrics | null;
}

export interface ServiceStatus {
	name: string;
	type: string;
	ok: boolean;
	rtt?: number | null;
	ms?: number | null;
	detail?: string;
	uptime24?: number | null;
}

export interface ContainerItem {
	id: string;
	name: string;
	image: string;
	state: string;
	status: string;
}

export interface LocalInfo {
	hostname?: string;
	kernel?: string;
	uptime_s?: number;
	load?: number[];
	mem_total_mb?: number;
	mem_avail_mb?: number;
	mem_used_mb?: number;
	mem_used_pct?: number;
	disk_total_gb?: number;
	disk_free_gb?: number;
	disk_used_pct?: number;
	inode_used_pct?: number;
	temp_c?: number;
	failed_units?: string[];
	reboot_required?: boolean;
	io_errors?: number;
	mmc?: {
		device?: string;
		life_a?: number;
		life_b?: number;
		eol_code?: number;
		eol?: string;
	} | null;
	docker_ok?: boolean;
	docker_running?: number;
	containers?: ContainerItem[];
}

export interface PiholeInfo {
	total?: number;
	blocked?: number;
	percent?: number;
	domains?: number;
	cached?: number;
	forwarded?: number;
	clients_active?: number;
	gravity_age_s?: number;
	top_blocked?: { domain: string; count: number }[];
	top_clients?: { ip: string; name?: string; count: number }[];
	history?: { ts: number; total: number; blocked: number }[];
}

export interface ScheduleItem {
	id: number;
	host: string;
	action: 'wake' | 'sleep' | 'reboot' | 'shutdown';
	at: string;
	days: string;
	enabled: number;
	last_run?: string | null;
}

export interface EventItem {
	ts: number;
	action: string;
	host: string;
	ok: boolean;
	detail: string;
}

export interface OverviewResponse {
	ts: number;
	sample_age_s: number;
	sample_ms: number;
	server_time: number;
	server_tz: string;
	loading?: boolean;
	ui: {
		title: string;
		refresh_s: number;
		default_history: string;
	};
	modules: {
		pihole: boolean;
		docker: boolean;
		mmc: boolean;
	};
	alerts: AlertItem[];
	hosts: HostStatus[];
	services: ServiceStatus[];
	local: LocalInfo | null;
	pihole: PiholeInfo | null;
	schedules: ScheduleItem[];
	events: EventItem[];
}

export interface HistoryResponse {
	hours: number;
	hosts: Record<
		string,
		{
			ts: number;
			ok: number;
			rtt: number | null;
		}[]
	>;
}

export interface AppConfig {
	server: {
		bind: string;
		port: number;
		token: string;
	};
	ui: {
		title: string;
		refresh_s: number;
		default_history: string;
	};
	runtime: {
		ssh_key: string;
		wake_timeout: number;
		wake_poll_s: number;
		sample_interval: number;
		retention_days: number;
		max_schedules: number;
		default_broadcasts: string[];
		db_path: string;
		events_path: string;
	};
	modules: {
		pihole: { enabled: boolean; api_url: string };
		docker: { enabled: boolean };
		mmc: { enabled: boolean };
	};
	hosts: {
		name: string;
		label?: string;
		ip: string;
		mac: string;
		os?: string;
		allow_power?: boolean;
		ssh_user?: string;
		ssh_port?: number;
		broadcasts?: string[];
	}[];
	checks: Record<string, unknown>[];
	alerts: {
		ntfy: string;
		telegram: { token: string; chat_id: string };
		cooldown_s: number;
		disk_pct: number;
		temp_c: number;
	};
}

export interface ConfigEnvelope {
	config: AppConfig;
	path: string;
	format: 'yaml' | 'json';
}
