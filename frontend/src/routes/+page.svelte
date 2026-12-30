<script lang="ts">
	import type { Mode, OverviewResponse } from '$lib/types';
	import { api } from '$lib/api';
	import { fmtAge } from '$lib/format';
	import Icon from '$lib/components/Icon.svelte';
	import LayoutB from '$lib/components/LayoutB.svelte';
	import SettingsTab from '$lib/components/SettingsTab.svelte';

	let mode = $state<Mode>('dark');

	let data = $state<OverviewResponse | null>(null);
	let loading = $state(true);
	let showSettingsDrawer = $state(false);
	let settingsDirty = $state(false);

	let wakeState = $state<Record<string, { remaining: number; total: number }>>({});
	let busyHost = $state<Record<string, string | null>>({});
	let toast = $state<{ msg: string; kind: 'ok' | 'err' } | null>(null);
	let toastTimer: ReturnType<typeof setTimeout> | null = null;

	const onlineCount = $derived(data ? data.hosts.filter((h) => h.online).length : 0);
	const totalCount = $derived(data ? data.hosts.length : 0);

	function showToast(msg: string, kind: 'ok' | 'err' = 'ok') {
		toast = { msg, kind };
		if (toastTimer) clearTimeout(toastTimer);
		toastTimer = setTimeout(() => (toast = null), 3500);
	}

	function applyMode(m: Mode) {
		document.documentElement.dataset.variant = 'b';
		document.documentElement.dataset.mode = m;
		try {
			localStorage.setItem('hc_mode', m);
		} catch {
			// ignore
		}
	}

	function toggleMode() {
		mode = mode === 'dark' ? 'light' : 'dark';
		applyMode(mode);
	}

	async function fetchOverview(quiet = false) {
		if (!quiet && !data) loading = true;
		try {
			const res = await api.overview();
			data = res;
			document.title = res.ui?.title || 'Home Control';
		} catch (e) {
			if (!quiet) {
				showToast(e instanceof Error ? e.message : 'Gagal memuat status', 'err');
			}
		} finally {
			loading = false;
		}
	}

	async function handleWake(name: string) {
		const total = 60;
		wakeState[name] = { remaining: total, total };
		const interval = setInterval(() => {
			const cur = wakeState[name];
			if (!cur) return;
			wakeState[name] = { ...cur, remaining: Math.max(0, cur.remaining - 1) };
		}, 1000);

		try {
			const res = await api.wake(name);
			if (res.already_online) showToast(`${name} sudah online`);
			else showToast(`${name} online (${res.online_after_s ?? '?'}s)`);
			await fetchOverview(true);
		} catch (err) {
			showToast(err instanceof Error ? err.message : `Wake ${name} gagal`, 'err');
		} finally {
			clearInterval(interval);
			const next = { ...wakeState };
			delete next[name];
			wakeState = next;
		}
	}

	async function handlePower(name: string, action: 'sleep' | 'reboot' | 'shutdown') {
		busyHost[name] = action;
		try {
			await api.power(name, action);
			showToast(`${action} dikirim ke ${name}`);
			await fetchOverview(true);
		} catch (err) {
			showToast(err instanceof Error ? err.message : `${action} gagal`, 'err');
		} finally {
			busyHost[name] = null;
		}
	}

	$effect(() => {
		try {
			const savedM = localStorage.getItem('hc_mode');
			if (savedM === 'dark' || savedM === 'light') mode = savedM;
		} catch {
			// ignore
		}
		applyMode(mode);
		fetchOverview();
	});

	$effect(() => {
		const refreshMs = Math.max(2, data?.ui?.refresh_s || 5) * 1000;
		const id = setInterval(() => {
			if (document.hidden || settingsDirty) return;
			fetchOverview(true);
		}, refreshMs);
		return () => clearInterval(id);
	});
</script>

<!-- Cockpit Header -->
<header
	class="sticky top-0 z-20 border-b backdrop-blur-md"
	style="background: color-mix(in srgb, var(--bg-elevated) 90%, transparent); border-color: var(--border);"
>
	<div class="mx-auto flex max-w-7xl items-center justify-between gap-2 px-3 py-2.5 sm:px-4">
		<div class="flex min-w-0 items-center gap-2.5">
			<span
				class="inline-block h-2.5 w-2.5 shrink-0"
				style="background: {onlineCount > 0 ? 'var(--ok)' : 'var(--text-dim)'};"
			></span>
			<div class="min-w-0">
				<h1 class="truncate text-sm font-bold uppercase tracking-wider sm:text-base">
					{data?.ui?.title || 'Home Control'}
				</h1>
				{#if data}
					<p class="hc-mono truncate text-[11px]" style="color: var(--text-dim);">
						{onlineCount}/{totalCount} ONLINE · SYNC {fmtAge(data.sample_age_s)}
					</p>
				{/if}
			</div>
		</div>

		<div class="flex shrink-0 items-center gap-1.5">
			{#if data && data.alerts.length > 0}
				<span
					class="hc-btn hidden items-center gap-1.5 border px-2 py-1 text-xs font-bold uppercase sm:flex"
					style="border-color: var(--err); background: var(--err-soft); color: var(--err);"
				>
					<Icon name="alert" size={13} />
					<span class="hc-mono">{data.alerts.length}</span>
				</span>
			{/if}

			<button
				type="button"
				class="hc-btn flex h-8 w-8 items-center justify-center border"
				style="border-color: var(--border); color: var(--text-muted);"
				onclick={() => fetchOverview(true)}
				aria-label="Refresh"
			>
				<Icon name="refresh" size={14} />
			</button>

			<button
				type="button"
				class="hc-btn flex h-8 w-8 items-center justify-center border"
				style="border-color: var(--border); color: var(--text-muted);"
				onclick={toggleMode}
				aria-label="Toggle dark/light mode"
			>
				<Icon name={mode === 'dark' ? 'sun' : 'moon'} size={14} />
			</button>

			<button
				type="button"
				class="hc-btn flex h-8 w-8 items-center justify-center border"
				style="border-color: {settingsDirty ? 'var(--warn)' : 'var(--border)'}; color: {settingsDirty ? 'var(--warn)' : 'var(--text-muted)'};"
				onclick={() => (showSettingsDrawer = true)}
				aria-label="Settings"
			>
				<Icon name="settings" size={14} />
			</button>
		</div>
	</div>
</header>

<!-- Main Split-Pane Cockpit -->
<main class="mx-auto max-w-7xl px-3 py-4 pb-10 sm:px-4">
	{#if loading && !data}
		<div class="grid gap-4 lg:grid-cols-12">
			<div class="hc-card h-56 animate-pulse lg:col-span-3"></div>
			<div class="hc-card h-72 animate-pulse lg:col-span-9"></div>
		</div>
	{:else if data}
		<LayoutB
			{data}
			{wakeState}
			{busyHost}
			onWake={handleWake}
			onPower={handlePower}
			onRefresh={() => fetchOverview(true)}
			onDirtyChange={(d) => (settingsDirty = d)}
			onToast={showToast}
		/>
	{/if}
</main>

<!-- Settings Slide-over Drawer -->
{#if showSettingsDrawer}
	<div class="fixed inset-0 z-40 flex justify-end bg-black/60">
		<div
			class="flex h-full w-full max-w-3xl flex-col border-l shadow-2xl"
			style="background: var(--bg); border-color: var(--border);"
		>
			<div
				class="flex items-center justify-between border-b px-4 py-3"
				style="border-color: var(--border); background: var(--bg-elevated);"
			>
				<div class="flex items-center gap-2">
					<Icon name="settings" size={16} style="color: var(--accent);" />
					<h2 class="text-xs font-bold uppercase tracking-wider">Settings · config.yaml</h2>
				</div>
				<button
					type="button"
					class="hc-btn flex h-8 w-8 items-center justify-center border"
					style="border-color: var(--border); color: var(--text-muted);"
					onclick={() => (showSettingsDrawer = false)}
					aria-label="Tutup Settings"
				>
					<Icon name="close" size={16} />
				</button>
			</div>
			<div class="flex-1 overflow-y-auto p-4">
				<SettingsTab
					variant="b"
					onDirtyChange={(d) => (settingsDirty = d)}
					onSaved={() => fetchOverview(true)}
					onToast={showToast}
				/>
			</div>
		</div>
	</div>
{/if}

<!-- Toast -->
{#if toast}
	<div
		class="fixed right-4 bottom-5 z-50 border px-4 py-2.5 text-xs font-medium shadow-lg"
		style="border-radius: var(--radius-sm); background: {toast.kind === 'err' ? 'var(--err-soft)' : 'var(--ok-soft)'}; border-color: {toast.kind === 'err' ? 'var(--err)' : 'var(--ok)'}; color: {toast.kind === 'err' ? 'var(--err)' : 'var(--ok)'}; backdrop-filter: blur(8px);"
	>
		{toast.msg}
	</div>
{/if}
