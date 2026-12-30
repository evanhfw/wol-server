<script lang="ts">
	import type { OverviewResponse, TabId, Variant } from '$lib/types';
	import { fmtNum, fmtPct } from '$lib/format';
	import HostCard from './HostCard.svelte';
	import { AlertTriangle, Cpu, Globe, ShieldCheck, Box } from 'lucide-svelte';

	interface Props {
		data: OverviewResponse;
		variant: Variant;
		wakeState: Record<string, { remaining: number; total: number }>;
		busyHost: Record<string, string | null>;
		onWake: (name: string) => void;
		onPower: (name: string, action: 'sleep' | 'reboot' | 'shutdown') => void;
		onNavigate: (tab: TabId) => void;
	}

	let { data, variant, wakeState, busyHost, onWake, onPower, onNavigate }: Props = $props();

	const wan = $derived(data.services.find((s) => s.type === 'wan' || s.name.toLowerCase() === 'wan'));
	const dns = $derived(data.services.find((s) => s.type === 'dns' || s.name.toLowerCase() === 'dns'));
</script>

<div class="space-y-4" id="alerts-section">
	{#if data.alerts.length > 0}
		<div class="space-y-2">
			{#each data.alerts as alert (alert.key)}
				<div
					class="flex items-start gap-2.5 border px-3.5 py-2.5 text-sm"
					style="border-radius: var(--radius-sm); background: {alert.level === 'error' ? 'var(--err-soft)' : 'var(--warn-soft)'}; border-color: {alert.level === 'error' ? 'var(--err)' : 'var(--warn)'}; color: {alert.level === 'error' ? 'var(--err)' : 'var(--warn)'};"
				>
					<AlertTriangle size={16} class="mt-0.5 shrink-0" />
					<span class="min-w-0 flex-1">{alert.text}</span>
				</div>
			{/each}
		</div>
	{/if}

	<!-- Host Grid -->
	{#if data.hosts.length === 0}
		<div class="hc-card p-6 text-center text-sm" style="color: var(--text-muted);">
			Belum ada host dikonfigurasi. Tambah host di tab
			<button class="underline" style="color: var(--accent);" onclick={() => onNavigate('settings')}>
				Settings
			</button>.
		</div>
	{:else}
		<div
			class="grid {variant === 'c' ? 'gap-4 lg:grid-cols-2' : variant === 'b' ? 'gap-2.5 xl:grid-cols-2' : 'gap-3.5 md:grid-cols-2'}"
		>
			{#each data.hosts as host, idx (host.name)}
				<HostCard
					{host}
					{variant}
					featured={idx === 0 && data.hosts.length % 2 === 1}
					waking={!!wakeState[host.name]}
					wakeRemaining={wakeState[host.name]?.remaining ?? 0}
					wakeTotal={wakeState[host.name]?.total ?? 60}
					busyAction={busyHost[host.name] ?? null}
					{onWake}
					{onPower}
				/>
			{/each}
		</div>
	{/if}

	<!-- Summary Strip -->
	{#if variant === 'c'}
		<div class="grid grid-cols-2 gap-3 lg:grid-cols-4">
			<button type="button" class="hc-card p-4 text-left" onclick={() => onNavigate('node')}>
				<div class="flex items-center gap-2 text-xs" style="color: var(--text-dim);">
					<Cpu size={14} /> Node
				</div>
				<div class="hc-mono mt-1.5 text-lg font-semibold">
					{data.local?.load?.[0]?.toFixed(2) ?? '—'}
				</div>
				<div class="hc-mono text-xs" style="color: var(--text-muted);">
					{fmtNum(data.local?.temp_c, '°C')} · Disk {fmtPct(data.local?.disk_used_pct)}
				</div>
			</button>

			<button type="button" class="hc-card p-4 text-left" onclick={() => onNavigate('network')}>
				<div class="flex items-center gap-2 text-xs" style="color: var(--text-dim);">
					<Globe size={14} /> WAN / DNS
				</div>
				<div
					class="mt-1.5 text-lg font-semibold"
					style="color: {wan?.ok && dns?.ok ? 'var(--ok)' : 'var(--warn)'};"
				>
					{wan?.ok ? 'Up' : 'Down'} / {dns?.ok ? 'Up' : 'Down'}
				</div>
				<div class="hc-mono text-xs" style="color: var(--text-muted);">
					{wan?.rtt != null ? fmtNum(wan.rtt, ' ms') : '—'}
				</div>
			</button>

			{#if data.modules.pihole}
				<button type="button" class="hc-card p-4 text-left" onclick={() => onNavigate('network')}>
					<div class="flex items-center gap-2 text-xs" style="color: var(--text-dim);">
						<ShieldCheck size={14} /> Pi-hole
					</div>
					<div class="hc-mono mt-1.5 text-lg font-semibold">
						{data.pihole ? fmtPct(data.pihole.percent) : '—'}
					</div>
					<div class="hc-mono text-xs" style="color: var(--text-muted);">
						{data.pihole?.blocked ?? 0} diblokir
					</div>
				</button>
			{/if}

			{#if data.modules.docker}
				<button type="button" class="hc-card p-4 text-left" onclick={() => onNavigate('network')}>
					<div class="flex items-center gap-2 text-xs" style="color: var(--text-dim);">
						<Box size={14} /> Docker
					</div>
					<div class="hc-mono mt-1.5 text-lg font-semibold">
						{data.local?.docker_ok === false ? 'Error' : data.local?.docker_running ?? 0}
					</div>
					<div class="text-xs" style="color: var(--text-muted);">container aktif</div>
				</button>
			{/if}
		</div>
	{:else}
		<div class="hc-card flex flex-wrap items-center gap-x-5 gap-y-2 {variant === 'b' ? 'px-3 py-2 text-xs' : 'px-4 py-3 text-sm'}">
			<button type="button" class="flex items-center gap-1.5" onclick={() => onNavigate('node')}>
				<Cpu size={14} style="color: var(--accent);" />
				<span class="hc-label" style="color: var(--text-dim);">Armbian</span>
				<span class="hc-mono font-medium">
					{data.local?.load?.[0]?.toFixed(2) ?? '—'} · {fmtNum(data.local?.temp_c, '°C')} · {fmtPct(data.local?.disk_used_pct)}
				</span>
			</button>

			<button type="button" class="flex items-center gap-1.5" onclick={() => onNavigate('network')}>
				<Globe size={14} style="color: {wan?.ok ? 'var(--ok)' : 'var(--err)'};" />
				<span class="hc-label" style="color: var(--text-dim);">WAN/DNS</span>
				<span class="hc-mono font-medium">
					{wan?.ok ? 'OK' : 'ERR'}/{dns?.ok ? 'OK' : 'ERR'}
					{#if wan?.rtt != null} ({fmtNum(wan.rtt, 'ms')}){/if}
				</span>
			</button>

			{#if data.modules.pihole}
				<button type="button" class="flex items-center gap-1.5" onclick={() => onNavigate('network')}>
					<ShieldCheck size={14} style="color: var(--ok);" />
					<span class="hc-label" style="color: var(--text-dim);">Pi-hole</span>
					<span class="hc-mono font-medium">{data.pihole ? fmtPct(data.pihole.percent) : '—'}</span>
				</button>
			{/if}

			{#if data.modules.docker}
				<button type="button" class="flex items-center gap-1.5" onclick={() => onNavigate('network')}>
					<Box size={14} style="color: {data.local?.docker_ok === false ? 'var(--err)' : 'var(--accent)'};" />
					<span class="hc-label" style="color: var(--text-dim);">Docker</span>
					<span class="hc-mono font-medium">
						{data.local?.docker_ok === false ? 'OFF' : `${data.local?.docker_running ?? 0} running`}
					</span>
				</button>
			{/if}
		</div>
	{/if}
</div>
