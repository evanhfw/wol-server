<script lang="ts">
	import type { OverviewResponse, Variant } from '$lib/types';
	import { fmtNum, fmtPct, fmtUptime } from '$lib/format';
	import Icon from './Icon.svelte';

	interface Props {
		data: OverviewResponse;
		variant: Variant;
	}

	let { data, variant }: Props = $props();
	const loc = $derived(data.local);
</script>

{#if !loc}
	<div class="hc-card p-6 text-center text-sm" style="color: var(--text-muted);">
		Data controller lokal belum tersedia.
	</div>
{:else}
	<div class="space-y-4">
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<div class="mb-3 flex flex-wrap items-center justify-between gap-2">
				<div class="flex items-center gap-2">
					<Icon name="cpu" size={16} style="color: var(--accent);" />
					<h2 class="hc-label text-sm font-semibold">{loc.hostname || 'Controller Node'}</h2>
				</div>
				<span class="hc-mono text-xs" style="color: var(--text-dim);">
					{loc.kernel || '—'} · up {fmtUptime(loc.uptime_s)}
				</span>
			</div>

			<div class="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
				<div class="hc-panel p-3">
					<div class="hc-label text-[11px]" style="color: var(--text-dim);">Load 1m</div>
					<div class="hc-mono text-lg font-semibold">{loc.load?.[0]?.toFixed(2) ?? '—'}</div>
				</div>
				<div class="hc-panel p-3">
					<div class="hc-label text-[11px]" style="color: var(--text-dim);">RAM</div>
					<div class="hc-mono text-lg font-semibold">{fmtPct(loc.mem_used_pct)}</div>
					<div class="hc-mono text-[11px]" style="color: var(--text-dim);">
						{loc.mem_used_mb ?? 0}/{loc.mem_total_mb ?? 0} MB
					</div>
				</div>
				<div class="hc-panel p-3">
					<div class="hc-label text-[11px]" style="color: var(--text-dim);">Disk</div>
					<div class="hc-mono text-lg font-semibold">{fmtPct(loc.disk_used_pct)}</div>
					<div class="hc-mono text-[11px]" style="color: var(--text-dim);">
						free {fmtNum(loc.disk_free_gb, ' GB')}
					</div>
				</div>
				<div class="hc-panel p-3">
					<div class="hc-label text-[11px]" style="color: var(--text-dim);">Inodes</div>
					<div class="hc-mono text-lg font-semibold">{fmtPct(loc.inode_used_pct)}</div>
				</div>
				<div class="hc-panel p-3">
					<div class="hc-label text-[11px]" style="color: var(--text-dim);">Suhu</div>
					<div
						class="hc-mono text-lg font-semibold"
						style="color: {(loc.temp_c ?? 0) >= 75 ? 'var(--err)' : (loc.temp_c ?? 0) >= 65 ? 'var(--warn)' : 'var(--text)'};"
					>
						{fmtNum(loc.temp_c, '°C')}
					</div>
				</div>
				<div class="hc-panel p-3">
					<div class="hc-label text-[11px]" style="color: var(--text-dim);">I/O Errors</div>
					<div
						class="hc-mono text-lg font-semibold"
						style="color: {(loc.io_errors ?? 0) > 0 ? 'var(--err)' : 'var(--ok)'};"
					>
						{loc.io_errors ?? 0}
					</div>
				</div>
			</div>

			{#if loc.reboot_required}
				<div
					class="mt-3 flex items-center gap-2 px-3 py-2 text-xs"
					style="border-radius: var(--radius-sm); background: var(--warn-soft); color: var(--warn);"
				>
					<Icon name="alert" size={14} /> Reboot diperlukan setelah pembaruan sistem.
				</div>
			{/if}

			{#if loc.failed_units && loc.failed_units.length > 0}
				<div class="mt-3">
					<div class="hc-label mb-1 text-[11px]" style="color: var(--err);">
						Failed systemd units ({loc.failed_units.length})
					</div>
					<div class="flex flex-wrap gap-1.5">
						{#each loc.failed_units as unit}
							<span
								class="hc-mono px-2 py-0.5 text-xs"
								style="border-radius: var(--radius-btn); background: var(--err-soft); color: var(--err);"
							>
								{unit}
							</span>
						{/each}
					</div>
				</div>
			{/if}
		</section>

		{#if data.modules.mmc}
			<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
				<div class="mb-3 flex items-center gap-2">
					<Icon name="drive" size={16} style="color: var(--accent);" />
					<h2 class="hc-label text-sm font-semibold">eMMC Health</h2>
				</div>
				{#if !loc.mmc}
					<p class="text-sm" style="color: var(--text-muted);">
						Data `mmc extcsd` tidak tersedia di host ini.
					</p>
				{:else}
					<div class="grid gap-3 sm:grid-cols-3">
						<div class="hc-panel p-3">
							<div class="hc-label text-[11px]" style="color: var(--text-dim);">Device</div>
							<div class="hc-mono text-sm font-semibold">{loc.mmc.device || '—'}</div>
						</div>
						<div class="hc-panel p-3">
							<div class="hc-label text-[11px]" style="color: var(--text-dim);">Wear A / B</div>
							<div class="hc-mono text-sm font-semibold">
								{loc.mmc.life_a ?? '—'}% / {loc.mmc.life_b ?? '—'}%
							</div>
						</div>
						<div class="hc-panel p-3">
							<div class="hc-label text-[11px]" style="color: var(--text-dim);">Pre-EOL</div>
							<div class="hc-mono text-sm font-semibold">{loc.mmc.eol || 'Normal'}</div>
						</div>
					</div>
				{/if}
			</section>
		{/if}
	</div>
{/if}
