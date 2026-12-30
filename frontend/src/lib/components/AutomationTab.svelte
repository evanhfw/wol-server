<script lang="ts">
	import type { HistoryResponse, OverviewResponse, Variant } from '$lib/types';
	import { fmtDateTime } from '$lib/format';
	import { api } from '$lib/api';
	import RttHistoryChart from './RttHistoryChart.svelte';
	import Icon from './Icon.svelte';

	interface Props {
		data: OverviewResponse;
		variant: Variant;
		onRefresh: () => Promise<void>;
		onToast: (msg: string, kind?: 'ok' | 'err') => void;
	}

	let { data, variant, onRefresh, onToast }: Props = $props();

	let host = $state('');
	let action = $state<'wake' | 'sleep' | 'reboot' | 'shutdown'>('wake');
	let at = $state('07:30');
	let days = $state('*');
	let submitting = $state(false);

	let hours = $state(24);
	let history = $state<HistoryResponse | null>(null);
	let loadingHist = $state(false);

	$effect(() => {
		if (!host && data.hosts.length > 0) host = data.hosts[0].name;
	});

	async function loadHistory(h: number) {
		hours = h;
		loadingHist = true;
		try {
			history = await api.history(h);
		} catch (e) {
			onToast(e instanceof Error ? e.message : 'Gagal memuat riwayat', 'err');
		} finally {
			loadingHist = false;
		}
	}

	$effect(() => {
		loadHistory(data.ui.default_history === '7d' ? 168 : 24);
	});

	async function handleAdd(e: SubmitEvent) {
		e.preventDefault();
		if (!host) return;
		submitting = true;
		try {
			await api.addSchedule({ host, action, at, days: days.trim() || '*' });
			onToast('Jadwal ditambahkan');
			await onRefresh();
		} catch (err) {
			onToast(err instanceof Error ? err.message : 'Gagal menambah jadwal', 'err');
		} finally {
			submitting = false;
		}
	}

	async function handleToggle(id: number) {
		try {
			await api.toggleSchedule(id);
			await onRefresh();
		} catch (err) {
			onToast(err instanceof Error ? err.message : 'Gagal mengubah jadwal', 'err');
		}
	}

	async function handleDelete(id: number) {
		try {
			await api.deleteSchedule(id);
			onToast('Jadwal dihapus');
			await onRefresh();
		} catch (err) {
			onToast(err instanceof Error ? err.message : 'Gagal menghapus jadwal', 'err');
		}
	}
</script>

<div class="space-y-4">
	<!-- Schedules -->
	<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
		<div class="mb-3 flex items-center justify-between gap-2">
			<div class="flex items-center gap-2">
				<Icon name="calendar" size={16} style="color: var(--accent);" />
				<h2 class="hc-label text-sm font-semibold">Jadwal</h2>
			</div>
			<span class="hc-mono text-xs" style="color: var(--text-dim);">
				TZ: {data.server_tz || 'local'}
			</span>
		</div>

		<form onsubmit={handleAdd} class="mb-4 grid gap-2 sm:grid-cols-5">
			<select bind:value={host} class="hc-input px-2.5 py-2 text-sm">
				{#each data.hosts as h (h.name)}
					<option value={h.name}>{h.name}</option>
				{/each}
			</select>
			<select bind:value={action} class="hc-input px-2.5 py-2 text-sm">
				<option value="wake">wake</option>
				<option value="sleep">sleep</option>
				<option value="reboot">reboot</option>
				<option value="shutdown">shutdown</option>
			</select>
			<input type="time" bind:value={at} class="hc-input hc-mono px-2.5 py-2 text-sm" required />
			<input
				type="text"
				bind:value={days}
				placeholder="* atau mon-fri"
				class="hc-input hc-mono px-2.5 py-2 text-sm"
			/>
			<button
				type="submit"
				class="hc-btn flex items-center justify-center gap-1.5 px-3 py-2 text-sm font-semibold"
				style="background: var(--accent); color: var(--accent-fg);"
				disabled={submitting || !host}
			>
				<Icon name="plus" size={15} /> Tambah
			</button>
		</form>

		{#if data.schedules.length === 0}
			<p class="text-sm" style="color: var(--text-muted);">Belum ada jadwal tersimpan.</p>
		{:else}
			<div class="space-y-2">
				{#each data.schedules as s (s.id)}
					<div class="hc-panel flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
						<div class="min-w-0">
							<span class="hc-mono font-semibold">{s.at}</span>
							<span class="mx-1.5" style="color: var(--text-dim);">·</span>
							<span class="font-medium">{s.action}</span>
							<span class="mx-1.5" style="color: var(--text-dim);">→</span>
							<span class="hc-mono">{s.host}</span>
							<span class="hc-mono ml-2 text-xs" style="color: var(--text-dim);">[{s.days}]</span>
						</div>
						<div class="flex items-center gap-2">
							<button
								type="button"
								class="hc-btn border px-2.5 py-1 text-xs font-medium"
								style="border-color: {s.enabled ? 'var(--ok)' : 'var(--border-strong)'}; color: {s.enabled ? 'var(--ok)' : 'var(--text-muted)'}; background: {s.enabled ? 'var(--ok-soft)' : 'transparent'};"
								onclick={() => handleToggle(s.id)}
							>
								{s.enabled ? 'Aktif' : 'Off'}
							</button>
							<button
								type="button"
								class="hc-btn flex h-7 w-7 items-center justify-center border"
								style="border-color: var(--border-strong); color: var(--err);"
								onclick={() => handleDelete(s.id)}
								aria-label="Hapus jadwal"
							>
								<Icon name="trash" size={13} />
							</button>
						</div>
					</div>
				{/each}
			</div>
		{/if}
	</section>

	<!-- History -->
	<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
		<div class="mb-3 flex flex-wrap items-center justify-between gap-2">
			<div class="flex items-center gap-2">
				<Icon name="history" size={16} style="color: var(--accent);" />
				<h2 class="hc-label text-sm font-semibold">Riwayat Uptime</h2>
			</div>
			<div class="flex gap-1.5">
				<button
					type="button"
					class="hc-btn border px-2.5 py-1 text-xs font-medium"
					style="border-color: {hours === 24 ? 'var(--accent)' : 'var(--border)'}; background: {hours === 24 ? 'var(--accent-soft)' : 'transparent'}; color: {hours === 24 ? 'var(--accent)' : 'var(--text-muted)'};"
					onclick={() => loadHistory(24)}
				>
					24 jam
				</button>
				<button
					type="button"
					class="hc-btn border px-2.5 py-1 text-xs font-medium"
					style="border-color: {hours === 168 ? 'var(--accent)' : 'var(--border)'}; background: {hours === 168 ? 'var(--accent-soft)' : 'transparent'}; color: {hours === 168 ? 'var(--accent)' : 'var(--text-muted)'};"
					onclick={() => loadHistory(168)}
				>
					7 hari
				</button>
			</div>
		</div>

		{#if loadingHist}
			<p class="text-sm" style="color: var(--text-muted);">Memuat riwayat…</p>
		{:else if !history || Object.keys(history.hosts || {}).length === 0}
			<p class="text-sm" style="color: var(--text-muted);">Belum ada data histori tersimpan.</p>
		{:else}
			<div class="space-y-3">
				{#each Object.entries(history.hosts) as [name, buckets] (name)}
					<div>
						<div class="mb-1 flex items-center justify-between text-xs">
							<span class="hc-mono font-semibold">{name}</span>
							<span class="hc-mono" style="color: var(--text-dim);">{buckets.length} bucket</span>
						</div>
						<div class="flex h-3.5 items-center gap-0.5">
							{#each buckets as b}
								<span
									class="h-full flex-1"
									title="{fmtDateTime(b.ts)} · {Math.round(b.ok * 100)}%"
									style="border-radius: {variant === 'b' ? '0' : '2px'}; background: {b.ok >= 0.9 ? 'var(--ok)' : b.ok > 0 ? 'var(--warn)' : 'var(--err)'};"
								></span>
							{/each}
						</div>
					</div>
				{/each}

				<div class="pt-2">
					<div class="hc-label mb-1.5 text-[11px]" style="color: var(--text-dim);">
						Grafik RTT Latency
					</div>
					<div class="hc-panel p-3">
						<RttHistoryChart {history} height={190} />
					</div>
				</div>
			</div>
		{/if}
	</section>

	<!-- Events -->
	<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
		<div class="mb-3 flex items-center gap-2">
			<Icon name="list" size={16} style="color: var(--accent);" />
			<h2 class="hc-label text-sm font-semibold">Aktivitas</h2>
		</div>
		{#if data.events.length === 0}
			<p class="text-sm" style="color: var(--text-muted);">Belum ada aktivitas tercatat.</p>
		{:else}
			<div class="overflow-x-auto">
				<table class="w-full text-left text-xs">
					<thead>
						<tr class="border-b hc-label" style="border-color: var(--border); color: var(--text-dim);">
							<th class="py-2 pr-3 font-medium">Waktu</th>
							<th class="py-2 pr-3 font-medium">Aksi</th>
							<th class="py-2 pr-3 font-medium">Host</th>
							<th class="py-2 pr-3 font-medium">Status</th>
							<th class="py-2 font-medium">Detail</th>
						</tr>
					</thead>
					<tbody class="divide-y" style="border-color: var(--border);">
						{#each data.events.slice(0, 20) as ev}
							<tr>
								<td class="hc-mono whitespace-nowrap py-2 pr-3" style="color: var(--text-muted);">
									{fmtDateTime(ev.ts)}
								</td>
								<td class="py-2 pr-3 font-medium">{ev.action}</td>
								<td class="hc-mono py-2 pr-3">{ev.host}</td>
								<td class="py-2 pr-3">
									<span
										class="px-1.5 py-0.5 font-medium"
										style="border-radius: var(--radius-btn); background: {ev.ok ? 'var(--ok-soft)' : 'var(--err-soft)'}; color: {ev.ok ? 'var(--ok)' : 'var(--err)'};"
									>
										{ev.ok ? 'OK' : 'ERR'}
									</span>
								</td>
								<td class="py-2" style="color: var(--text-muted);">{ev.detail}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>
</div>
