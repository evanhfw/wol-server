<script lang="ts">
	import type { OverviewResponse, Variant } from '$lib/types';
	import { fmtAge, fmtNum, fmtPct } from '$lib/format';
	import PiholeChart from './PiholeChart.svelte';
	import Icon from './Icon.svelte';

	interface Props {
		data: OverviewResponse;
		variant: Variant;
	}

	let { data, variant }: Props = $props();
</script>

<div class="space-y-4">
	<!-- Services -->
	<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
		<div class="mb-3 flex items-center gap-2">
			<Icon name="globe" size={16} style="color: var(--accent);" />
			<h2 class="hc-label text-sm font-semibold">Services & Checks</h2>
		</div>
		{#if data.services.length === 0}
			<p class="text-sm" style="color: var(--text-muted);">Belum ada service check aktif.</p>
		{:else}
			<div class="divide-y" style="border-color: var(--border);">
				{#each data.services as svc (svc.name)}
					<div class="flex flex-wrap items-center justify-between gap-2 py-2.5 text-sm">
						<div class="flex items-center gap-2.5 min-w-0">
							<span
								class="inline-block h-2.5 w-2.5 shrink-0 {variant === 'b' ? 'rounded-none' : 'rounded-full'}"
								style="background: {svc.ok ? 'var(--ok)' : 'var(--err)'};"
							></span>
							<div class="min-w-0">
								<div class="truncate font-medium">{svc.name}</div>
								<div class="truncate text-xs" style="color: var(--text-dim);">
									{svc.type}{svc.detail ? ` · ${svc.detail}` : ''}
								</div>
							</div>
						</div>
						<div class="hc-mono flex items-center gap-3 text-xs">
							<span style="color: var(--text-muted);">
								{fmtNum(svc.rtt ?? svc.ms, ' ms')}
							</span>
							{#if svc.uptime24 != null}
								<span style="color: var(--text-dim);">{fmtPct(svc.uptime24)}</span>
							{/if}
							<span
								class="px-2 py-0.5 font-semibold"
								style="border-radius: var(--radius-btn); background: {svc.ok ? 'var(--ok-soft)' : 'var(--err-soft)'}; color: {svc.ok ? 'var(--ok)' : 'var(--err)'};"
							>
								{svc.ok ? 'UP' : 'DOWN'}
							</span>
						</div>
					</div>
				{/each}
			</div>
		{/if}
	</section>

	<!-- Pi-hole -->
	{#if data.modules.pihole}
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<div class="mb-3 flex items-center gap-2">
				<Icon name="shield" size={16} style="color: var(--ok);" />
				<h2 class="hc-label text-sm font-semibold">Pi-hole</h2>
			</div>
			{#if !data.pihole}
				<p class="text-sm" style="color: var(--text-muted);">
					Data Pi-hole belum tersedia (cek `modules.pihole.api_url` di Settings).
				</p>
			{:else}
				<div class="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
					<div class="hc-panel p-3">
						<div class="hc-label text-[11px]" style="color: var(--text-dim);">Queries</div>
						<div class="hc-mono text-lg font-semibold">{data.pihole.total ?? 0}</div>
					</div>
					<div class="hc-panel p-3">
						<div class="hc-label text-[11px]" style="color: var(--text-dim);">Blocked</div>
						<div class="hc-mono text-lg font-semibold" style="color: var(--ok);">
							{data.pihole.blocked ?? 0}
						</div>
					</div>
					<div class="hc-panel p-3">
						<div class="hc-label text-[11px]" style="color: var(--text-dim);">Block %</div>
						<div class="hc-mono text-lg font-semibold">{fmtPct(data.pihole.percent)}</div>
					</div>
					<div class="hc-panel p-3">
						<div class="hc-label text-[11px]" style="color: var(--text-dim);">Gravity</div>
						<div class="hc-mono text-lg font-semibold">{fmtAge(data.pihole.gravity_age_s)}</div>
					</div>
				</div>

				{#if data.pihole.history && data.pihole.history.length > 1}
					<div class="mt-4">
						<div class="hc-label mb-1.5 text-[11px]" style="color: var(--text-dim);">
							Aktivitas DNS (Allowed vs Blocked)
						</div>
						<div class="hc-panel p-3">
							<PiholeChart history={data.pihole.history} height={175} />
						</div>
					</div>
				{/if}

				{#if data.pihole.top_blocked && data.pihole.top_blocked.length > 0}
					{@const maxCount = Math.max(1, ...data.pihole.top_blocked.map((x) => x.count))}
					<div class="mt-3">
						<div class="hc-label mb-1.5 text-[11px]" style="color: var(--text-dim);">
							Top Blocked Domains
						</div>
						<div class="space-y-1.5">
							{#each data.pihole.top_blocked.slice(0, 6) as item}
								<div class="hc-panel relative overflow-hidden px-3 py-1.5 text-xs">
									<div
										class="absolute inset-y-0 left-0 opacity-15"
										style="width: {(item.count / maxCount) * 100}%; background: var(--ok);"
									></div>
									<div class="relative flex items-center justify-between gap-2">
										<span class="truncate">{item.domain}</span>
										<span class="hc-mono shrink-0" style="color: var(--text-muted);">{item.count}</span>
									</div>
								</div>
							{/each}
						</div>
					</div>
				{/if}
			{/if}
		</section>
	{/if}

	<!-- Docker -->
	{#if data.modules.docker}
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<div class="mb-3 flex items-center justify-between gap-2">
				<div class="flex items-center gap-2">
					<Icon name="box" size={16} style="color: var(--accent);" />
					<h2 class="hc-label text-sm font-semibold">Docker Containers</h2>
				</div>
				{#if data.local?.docker_running != null}
					<span class="hc-mono text-xs" style="color: var(--text-muted);">
						{data.local.docker_running} berjalan
					</span>
				{/if}
			</div>

			{#if data.local?.docker_ok === false}
				<p class="text-sm" style="color: var(--err);">Docker daemon tidak merespons.</p>
			{:else if !data.local?.containers || data.local.containers.length === 0}
				<p class="text-sm" style="color: var(--text-muted);">Tidak ada container ditemukan.</p>
			{:else}
				<div class="grid gap-2 sm:grid-cols-2">
					{#each data.local.containers as c (c.id)}
						<div class="hc-panel flex items-center justify-between gap-2 px-3 py-2 text-xs">
							<div class="min-w-0">
								<div class="truncate font-semibold">{c.name}</div>
								<div class="truncate" style="color: var(--text-dim);">{c.image}</div>
							</div>
							<span
								class="hc-mono shrink-0 px-2 py-0.5 font-medium"
								style="border-radius: var(--radius-btn); background: {c.state === 'running' ? 'var(--ok-soft)' : 'var(--warn-soft)'}; color: {c.state === 'running' ? 'var(--ok)' : 'var(--warn)'};"
							>
								{c.state}
							</span>
						</div>
					{/each}
				</div>
			{/if}
		</section>
	{/if}
</div>
