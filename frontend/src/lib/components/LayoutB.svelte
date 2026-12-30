<script lang="ts">
	import type { OverviewResponse } from '$lib/types';
	import { fmtDateTime, fmtNum, fmtPct, fmtUptime, sparklinePath } from '$lib/format';
	import Icon from './Icon.svelte';
	import { Badge } from '$lib/components/ui/badge';
	import { Button } from '$lib/components/ui/button';
	import { Card } from '$lib/components/ui/card';
	import { Separator } from '$lib/components/ui/separator';
	import AutomationTab from './AutomationTab.svelte';
	import NetworkTab from './NetworkTab.svelte';
	import NodeTab from './NodeTab.svelte';
	import SettingsTab from './SettingsTab.svelte';

	interface Props {
		data: OverviewResponse;
		wakeState: Record<string, { remaining: number; total: number }>;
		busyHost: Record<string, string | null>;
		onWake: (name: string) => void;
		onPower: (name: string, action: 'sleep' | 'reboot' | 'shutdown') => void;
		onRefresh: () => Promise<void>;
		onDirtyChange: (dirty: boolean) => void;
		onToast: (msg: string, kind?: 'ok' | 'err') => void;
	}

	let { data, wakeState, busyHost, onWake, onPower, onRefresh, onDirtyChange, onToast }: Props =
		$props();

	type PaneSelection =
		| { kind: 'host'; name: string }
		| { kind: 'system' }
		| { kind: 'auto' }
		| { kind: 'settings' };

	let selection = $state<PaneSelection | null>(null);
	let confirmAction = $state<'sleep' | 'reboot' | 'shutdown' | null>(null);

	const effectiveSelection = $derived<PaneSelection>(
		selection ?? (data.hosts.length > 0 ? { kind: 'host', name: data.hosts[0].name } : { kind: 'system' })
	);

	const activeHost = $derived(
		effectiveSelection.kind === 'host'
			? data.hosts.find((h) => h.name === effectiveSelection.name) ?? data.hosts[0] ?? null
			: null
	);
	const spark = $derived(sparklinePath(activeHost?.rtt_tail, 320, 64));

	function selectHost(name: string) {
		confirmAction = null;
		selection = { kind: 'host', name };
	}
</script>

<!-- LAYOUT B: Split-Pane Sidebar Cockpit (Master-Detail, No Top Tab Bar) -->
<div class="grid gap-4 lg:grid-cols-12">
	<!-- Left Persistent Sidebar -->
	<aside class="space-y-3 lg:col-span-4 xl:col-span-3">
		<Card class="p-2 gap-0 shadow-none">
			<div class="px-2 py-1.5 text-[10px] font-semibold uppercase tracking-widest" style="color: var(--text-dim);">
				Hosts ({data.hosts.filter((h) => h.online).length}/{data.hosts.length})
			</div>
			<div class="space-y-1">
				{#each data.hosts as h (h.name)}
					{@const isSelected = effectiveSelection.kind === 'host' && effectiveSelection.name === h.name}
					<button
						type="button"
						class="hc-btn flex w-full items-center justify-between gap-2 px-2.5 py-2 text-left text-xs"
						style="background: {isSelected ? 'var(--accent-soft)' : 'transparent'}; color: {isSelected ? 'var(--accent)' : 'var(--text)'}; border: 1px solid {isSelected ? 'var(--accent)' : 'transparent'};"
						onclick={() => selectHost(h.name)}
					>
						<div class="flex items-center gap-2 min-w-0">
							<span
								class="h-2 w-2 shrink-0"
								style="background: {wakeState[h.name] ? 'var(--warn)' : h.online ? 'var(--ok)' : 'var(--err)'};"
							></span>
							<div class="min-w-0">
								<div class="truncate font-semibold">{h.name}</div>
								<div class="hc-mono truncate text-[10px]" style="color: var(--text-dim);">{h.ip}</div>
							</div>
						</div>
						<Badge
							variant={h.online ? 'secondary' : 'outline'}
							class="hc-mono shrink-0 text-[10px] px-1.5 py-0"
						>
							{h.online && h.rtt != null ? fmtNum(h.rtt, 'ms') : h.online ? 'UP' : 'OFF'}
						</Badge>
					</button>
				{/each}
			</div>
		</Card>

		<Card class="p-2 gap-0 shadow-none">
			<div class="px-2 py-1.5 text-[10px] font-semibold uppercase tracking-widest" style="color: var(--text-dim);">
				Controller
			</div>
			<div class="space-y-1">
				<button
					type="button"
					class="hc-btn flex w-full items-center gap-2 px-2.5 py-2 text-left text-xs"
					style="background: {effectiveSelection.kind === 'system' ? 'var(--accent-soft)' : 'transparent'}; color: {effectiveSelection.kind === 'system' ? 'var(--accent)' : 'var(--text)'}; border: 1px solid {effectiveSelection.kind === 'system' ? 'var(--accent)' : 'transparent'};"
					onclick={() => (selection = { kind: 'system' })}
				>
					<Icon name="cpu" size={14} />
					<span class="flex-1">Node & Network</span>
					<span class="hc-mono text-[10px]" style="color: var(--text-dim);">
						{fmtNum(data.local?.temp_c, '°')}
					</span>
				</button>
				<button
					type="button"
					class="hc-btn flex w-full items-center gap-2 px-2.5 py-2 text-left text-xs"
					style="background: {effectiveSelection.kind === 'auto' ? 'var(--accent-soft)' : 'transparent'}; color: {effectiveSelection.kind === 'auto' ? 'var(--accent)' : 'var(--text)'}; border: 1px solid {effectiveSelection.kind === 'auto' ? 'var(--accent)' : 'transparent'};"
					onclick={() => (selection = { kind: 'auto' })}
				>
					<Icon name="calendar" size={14} />
					<span class="flex-1">Schedules & Log</span>
					<span class="hc-mono text-[10px]" style="color: var(--text-dim);">{data.schedules.length}</span>
				</button>
				<button
					type="button"
					class="hc-btn flex w-full items-center gap-2 px-2.5 py-2 text-left text-xs"
					style="background: {effectiveSelection.kind === 'settings' ? 'var(--accent-soft)' : 'transparent'}; color: {effectiveSelection.kind === 'settings' ? 'var(--accent)' : 'var(--text)'}; border: 1px solid {effectiveSelection.kind === 'settings' ? 'var(--accent)' : 'transparent'};"
					onclick={() => (selection = { kind: 'settings' })}
				>
					<Icon name="settings" size={14} />
					<span>Config (YAML)</span>
				</button>
			</div>
		</Card>

		{#if data.alerts.length > 0}
			<div class="hc-card border p-2.5" style="border-color: var(--err); background: var(--err-soft);">
				<div class="mb-1 flex items-center gap-1.5 text-[10px] font-bold uppercase" style="color: var(--err);">
					<Icon name="alert" size={12} /> {data.alerts.length} Alert
				</div>
				{#each data.alerts.slice(0, 3) as a}
					<p class="truncate text-[11px]" style="color: var(--err);">• {a.text}</p>
				{/each}
			</div>
		{/if}
	</aside>

	<!-- Right Focus Stage -->
	<div class="min-w-0 lg:col-span-8 xl:col-span-9">
		{#if effectiveSelection.kind === 'host' && activeHost}
			{@const m = activeHost.metrics}
			{@const waking = !!wakeState[activeHost.name]}
			<Card class="space-y-4 p-4 gap-0 shadow-none">
				<div class="flex flex-wrap items-start justify-between gap-3">
					<div>
						<div class="flex items-center gap-2">
							<Icon name="server" size={18} style="color: {activeHost.online ? 'var(--ok)' : 'var(--err)'};" />
							<h2 class="text-lg font-bold tracking-tight">{activeHost.label || activeHost.name}</h2>
						</div>
						<p class="hc-mono mt-1 text-xs" style="color: var(--text-muted);">
							{activeHost.name} · {activeHost.ip} · {activeHost.mac}
						</p>
					</div>

					<div class="flex flex-wrap gap-2">
						{#if !activeHost.online}
							<Button
								size="sm"
								class="gap-1.5 text-xs font-bold uppercase"
								disabled={waking}
								onclick={() => onWake(activeHost.name)}
							>
								<Icon name="zap" size={14} />
								{waking ? `Waking ${wakeState[activeHost.name].remaining}s` : 'Wake Host'}
							</Button>
						{:else if activeHost.allow_power}
							{#if confirmAction}
								<Button
									size="sm"
									variant="outline"
									class="text-xs"
									onclick={() => (confirmAction = null)}
								>
									Batal
								</Button>
								<Button
									size="sm"
									variant="destructive"
									class="text-xs font-bold uppercase"
									onclick={() => {
										const act = confirmAction;
										confirmAction = null;
										if (act) onPower(activeHost.name, act);
									}}
								>
									Konfirmasi {confirmAction}
								</Button>
							{:else}
								<Button
									size="sm"
									variant="outline"
									class="gap-1 text-xs uppercase"
									disabled={!!busyHost[activeHost.name]}
									onclick={() => (confirmAction = 'sleep')}
								>
									<Icon name="sleep" size={13} /> Sleep
								</Button>
								<Button
									size="sm"
									variant="outline"
									class="gap-1 text-xs uppercase"
									disabled={!!busyHost[activeHost.name]}
									onclick={() => (confirmAction = 'reboot')}
								>
									<Icon name="refresh" size={13} /> Reboot
								</Button>
								<Button
									size="sm"
									variant="destructive"
									class="gap-1 text-xs uppercase"
									disabled={!!busyHost[activeHost.name]}
									onclick={() => (confirmAction = 'shutdown')}
								>
									<Icon name="power" size={13} /> Shutdown
								</Button>
							{/if}
						{/if}
					</div>
				</div>
				<Separator />

				<!-- Large Metrics Grid -->
				{#if activeHost.online && m}
					<div class="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
						<div class="hc-panel p-3">
							<div class="text-[10px] uppercase" style="color: var(--text-dim);">CPU</div>
							<div class="hc-mono mt-1 text-xl font-bold">{fmtPct(m.cpu_pct)}</div>
						</div>
						<div class="hc-panel p-3">
							<div class="text-[10px] uppercase" style="color: var(--text-dim);">RAM</div>
							<div class="hc-mono mt-1 text-xl font-bold">{fmtPct(m.mem_used_pct)}</div>
						</div>
						<div class="hc-panel p-3">
							<div class="text-[10px] uppercase" style="color: var(--text-dim);">Disk</div>
							<div class="hc-mono mt-1 text-xl font-bold">{fmtPct(m.disk_used_pct)}</div>
						</div>
						<div class="hc-panel p-3">
							<div class="text-[10px] uppercase" style="color: var(--text-dim);">Temp</div>
							<div class="hc-mono mt-1 text-xl font-bold">{fmtNum(m.temp_c, '°C')}</div>
						</div>
						<div class="hc-panel col-span-2 p-3 sm:col-span-1">
							<div class="text-[10px] uppercase" style="color: var(--text-dim);">Uptime</div>
							<div class="hc-mono mt-1 text-xl font-bold">{fmtUptime(m.uptime_s)}</div>
						</div>
					</div>
				{:else if activeHost.online && activeHost.ssh_ok === false}
					<div class="hc-panel px-3 py-2 text-xs" style="color: var(--warn);">
						Online tanpa SSH metrics: {activeHost.ssh_error || 'cek SSH key'}
					</div>
				{:else}
					<div class="hc-panel px-4 py-6 text-center text-xs" style="color: var(--text-dim);">
						Host offline — tekan <strong>Wake Host</strong> untuk mengirim magic packet.
					</div>
				{/if}

				<!-- Telemetry -->
				<div class="grid gap-3 md:grid-cols-2">
					<div class="hc-panel p-3">
						<div class="mb-2 flex justify-between text-[10px] uppercase" style="color: var(--text-dim);">
							<span>Uptime 24h Bars</span>
							<span class="hc-mono">{activeHost.uptime24 != null ? `${activeHost.uptime24.toFixed(1)}%` : '—'}</span>
						</div>
						<div class="flex h-6 items-center gap-0.5">
							{#each activeHost.bars24?.length ? activeHost.bars24 : Array(24).fill(null) as b}
								<span
									class="h-full flex-1"
									style="background: {b == null ? 'var(--border)' : b >= 0.9 ? 'var(--ok)' : b > 0 ? 'var(--warn)' : 'var(--err)'};"
								></span>
							{/each}
						</div>
					</div>

					<div class="hc-panel p-3">
						<div class="mb-1 flex justify-between text-[10px] uppercase" style="color: var(--text-dim);">
							<span>RTT Latency</span>
							<span class="hc-mono">{fmtNum(activeHost.rtt, ' ms')}</span>
						</div>
						{#if spark}
							<svg viewBox="0 0 320 64" class="h-14 w-full">
								<path d={spark} fill="none" stroke="var(--accent)" stroke-width="2" />
							</svg>
						{:else}
							<div class="py-4 text-[11px]" style="color: var(--text-dim);">No RTT history yet.</div>
						{/if}
					</div>
				</div>

				{#if m?.top?.length}
					<div class="hc-panel p-3">
						<div class="mb-2 text-[10px] uppercase" style="color: var(--text-dim);">Top Processes</div>
						<div class="space-y-1 text-xs">
							{#each m.top.slice(0, 5) as p}
								<div class="flex justify-between">
									<span class="hc-mono truncate">{p.name}</span>
									<span class="hc-mono font-semibold">{fmtPct(p.cpu)}</span>
								</div>
							{/each}
						</div>
					</div>
				{/if}

				<!-- Recent events for this host -->
				<div class="hc-panel p-3">
					<div class="mb-2 text-[10px] uppercase" style="color: var(--text-dim);">Recent Log</div>
					{#each data.events.filter((e) => e.host === activeHost.name).slice(0, 4) as ev}
						<div class="flex justify-between gap-2 py-1 text-[11px]">
							<span class="hc-mono" style="color: var(--text-dim);">{fmtDateTime(ev.ts)}</span>
							<span class="flex-1 truncate">{ev.action} · {ev.detail}</span>
							<span style="color: {ev.ok ? 'var(--ok)' : 'var(--err)'};">{ev.ok ? 'OK' : 'ERR'}</span>
						</div>
					{:else}
						<div class="text-[11px]" style="color: var(--text-dim);">Belum ada log untuk host ini.</div>
					{/each}
				</div>
			</Card>
		{:else if effectiveSelection.kind === 'system'}
			<div class="space-y-4">
				<NodeTab {data} variant="b" />
				<NetworkTab {data} variant="b" />
			</div>
		{:else if effectiveSelection.kind === 'auto'}
			<AutomationTab {data} variant="b" {onRefresh} {onToast} />
		{:else if effectiveSelection.kind === 'settings'}
			<SettingsTab variant="b" {onDirtyChange} onSaved={onRefresh} {onToast} />
		{/if}
	</div>
</div>
