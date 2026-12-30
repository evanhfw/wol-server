<script lang="ts">
	import type { AppConfig, Variant } from '$lib/types';
	import { api } from '$lib/api';
	import Icon from './Icon.svelte';

	interface Props {
		variant: Variant;
		onDirtyChange: (dirty: boolean) => void;
		onSaved: () => Promise<void>;
		onToast: (msg: string, kind?: 'ok' | 'err') => void;
	}

	let { variant, onDirtyChange, onSaved, onToast }: Props = $props();

	let configPath = $state('');
	let configFormat = $state<'yaml' | 'json'>('yaml');
	let originalJson = $state('');
	let draft = $state<AppConfig | null>(null);
	let broadcastsText = $state('');
	let checksText = $state('[]');
	let checksError = $state('');
	let loading = $state(true);
	let saving = $state(false);

	const dirty = $derived(
		draft !== null &&
			(JSON.stringify(draft) !== originalJson ||
				broadcastsText !== (JSON.parse(originalJson || '{}')?.runtime?.default_broadcasts || []).join(', ') ||
				checksText !== JSON.stringify(JSON.parse(originalJson || '{}')?.checks || [], null, 2))
	);

	$effect(() => {
		onDirtyChange(dirty);
	});

	async function load() {
		loading = true;
		try {
			const env = await api.getConfig();
			configPath = env.path;
			configFormat = env.format;
			draft = structuredClone(env.config);
			originalJson = JSON.stringify(env.config);
			broadcastsText = (env.config.runtime?.default_broadcasts || []).join(', ');
			checksText = JSON.stringify(env.config.checks || [], null, 2);
			checksError = '';
		} catch (e) {
			onToast(e instanceof Error ? e.message : 'Gagal memuat config', 'err');
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		load();
	});

	function resetDraft() {
		if (!originalJson) return;
		const parsed = JSON.parse(originalJson) as AppConfig;
		draft = parsed;
		broadcastsText = (parsed.runtime?.default_broadcasts || []).join(', ');
		checksText = JSON.stringify(parsed.checks || [], null, 2);
		checksError = '';
	}

	function addHost() {
		if (!draft) return;
		draft.hosts = [
			...draft.hosts,
			{
				name: `host${draft.hosts.length + 1}`,
				label: 'Host Baru',
				ip: '192.168.18.100',
				mac: '00:00:00:00:00:00',
				os: 'linux',
				allow_power: false,
				ssh_user: '',
				ssh_port: 22
			}
		];
	}

	function removeHost(idx: number) {
		if (!draft) return;
		draft.hosts = draft.hosts.filter((_, i) => i !== idx);
	}

	async function handleSave() {
		if (!draft) return;
		let parsedChecks: Record<string, unknown>[];
		try {
			const p = JSON.parse(checksText);
			if (!Array.isArray(p)) throw new Error('checks harus berupa array JSON');
			parsedChecks = p;
			checksError = '';
		} catch (e) {
			checksError = e instanceof Error ? e.message : 'JSON checks tidak valid';
			return;
		}

		saving = true;
		try {
			const payload: AppConfig = {
				...draft,
				runtime: {
					...draft.runtime,
					default_broadcasts: broadcastsText
						.split(',')
						.map((s) => s.trim())
						.filter(Boolean)
				},
				checks: parsedChecks
			};
			const res = await api.saveConfig(payload);
			draft = structuredClone(res.config);
			originalJson = JSON.stringify(res.config);
			broadcastsText = (res.config.runtime?.default_broadcasts || []).join(', ');
			checksText = JSON.stringify(res.config.checks || [], null, 2);
			onToast('Konfigurasi disimpan');
			await onSaved();
		} catch (e) {
			onToast(e instanceof Error ? e.message : 'Gagal menyimpan config', 'err');
		} finally {
			saving = false;
		}
	}
</script>

{#if loading || !draft}
	<div class="hc-card p-6 text-center text-sm" style="color: var(--text-muted);">
		Memuat konfigurasi…
	</div>
{:else}
	<div class="space-y-4 pb-20">
		<div class="flex flex-wrap items-center justify-between gap-2 text-xs" style="color: var(--text-muted);">
			<div class="flex items-center gap-2">
				<Icon name="settings" size={14} style="color: var(--accent);" />
				<span>File aktif:</span>
				<code class="hc-mono" style="color: var(--text);">{configPath}</code>
				<span class="uppercase px-1.5 py-0.5 hc-panel">{configFormat}</span>
			</div>
			<span>Secret bertanda <code>***</code> tidak berubah jika dibiarkan.</span>
		</div>

		<!-- UI & Server -->
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<h2 class="hc-label mb-3 text-sm font-semibold">Umum, UI & Server</h2>
			<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Judul Dashboard</span>
					<input class="hc-input w-full px-3 py-2 text-sm" bind:value={draft.ui.title} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Interval Refresh UI (detik)</span>
					<input
						type="number"
						min="2"
						max="120"
						class="hc-input hc-mono w-full px-3 py-2 text-sm"
						bind:value={draft.ui.refresh_s}
					/>
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Default Riwayat</span>
					<select class="hc-input w-full px-3 py-2 text-sm" bind:value={draft.ui.default_history}>
						<option value="24h">24 jam</option>
						<option value="7d">7 hari</option>
					</select>
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Bind Address</span>
					<input class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.server.bind} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Port</span>
					<input
						type="number"
						min="1"
						max="65535"
						class="hc-input hc-mono w-full px-3 py-2 text-sm"
						bind:value={draft.server.port}
					/>
				</label>
			</div>
		</section>

		<!-- Runtime -->
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<h2 class="hc-label mb-3 text-sm font-semibold">Runtime & Storage</h2>
			<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">SSH Key Path</span>
					<input class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.runtime.ssh_key} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Wake Timeout (s)</span>
					<input
						type="number"
						min="5"
						class="hc-input hc-mono w-full px-3 py-2 text-sm"
						bind:value={draft.runtime.wake_timeout}
					/>
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Wake Poll Interval (s)</span>
					<input
						type="number"
						min="1"
						class="hc-input hc-mono w-full px-3 py-2 text-sm"
						bind:value={draft.runtime.wake_poll_s}
					/>
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Sample Interval (s)</span>
					<input
						type="number"
						min="5"
						class="hc-input hc-mono w-full px-3 py-2 text-sm"
						bind:value={draft.runtime.sample_interval}
					/>
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Retensi Histori (hari)</span>
					<input
						type="number"
						min="1"
						class="hc-input hc-mono w-full px-3 py-2 text-sm"
						bind:value={draft.runtime.retention_days}
					/>
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Maksimal Jadwal</span>
					<input
						type="number"
						min="1"
						class="hc-input hc-mono w-full px-3 py-2 text-sm"
						bind:value={draft.runtime.max_schedules}
					/>
				</label>
				<label class="space-y-1 text-xs sm:col-span-2 lg:col-span-3">
					<span style="color: var(--text-muted);">Default WoL Broadcasts (pisahkan dengan koma)</span>
					<input class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={broadcastsText} />
				</label>
				<label class="space-y-1 text-xs sm:col-span-2 lg:col-span-2">
					<span style="color: var(--text-muted);">SQLite DB Path</span>
					<input class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.runtime.db_path} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Events JSONL Path</span>
					<input class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.runtime.events_path} />
				</label>
			</div>
		</section>

		<!-- Modules -->
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<h2 class="hc-label mb-3 text-sm font-semibold">Modul Monitoring</h2>
			<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
				<label class="hc-panel flex items-center gap-2.5 px-3 py-2.5 text-sm">
					<input type="checkbox" bind:checked={draft.modules.pihole.enabled} />
					<span>Pi-hole</span>
				</label>
				<label class="hc-panel flex items-center gap-2.5 px-3 py-2.5 text-sm">
					<input type="checkbox" bind:checked={draft.modules.docker.enabled} />
					<span>Docker</span>
				</label>
				<label class="hc-panel flex items-center gap-2.5 px-3 py-2.5 text-sm">
					<input type="checkbox" bind:checked={draft.modules.mmc.enabled} />
					<span>eMMC (mmc)</span>
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Pi-hole API URL</span>
					<input class="hc-input hc-mono w-full px-3 py-1.5 text-xs" bind:value={draft.modules.pihole.api_url} />
				</label>
			</div>
		</section>

		<!-- Hosts -->
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<div class="mb-3 flex items-center justify-between gap-2">
				<h2 class="hc-label text-sm font-semibold">Hosts ({draft.hosts.length})</h2>
				<button
					type="button"
					class="hc-btn flex items-center gap-1 border px-2.5 py-1 text-xs font-medium"
					style="border-color: var(--accent); color: var(--accent);"
					onclick={addHost}
				>
					<Icon name="plus" size={13} /> Tambah Host
				</button>
			</div>
			<div class="space-y-3">
				{#each draft.hosts as host, idx (idx)}
					<div class="hc-panel grid gap-2.5 p-3 sm:grid-cols-2 lg:grid-cols-4">
						<label class="space-y-1 text-xs">
							<span style="color: var(--text-dim);">Name (ID)</span>
							<input class="hc-input hc-mono w-full px-2.5 py-1.5 text-xs" bind:value={host.name} />
						</label>
						<label class="space-y-1 text-xs">
							<span style="color: var(--text-dim);">Label</span>
							<input class="hc-input w-full px-2.5 py-1.5 text-xs" bind:value={host.label} />
						</label>
						<label class="space-y-1 text-xs">
							<span style="color: var(--text-dim);">IP</span>
							<input class="hc-input hc-mono w-full px-2.5 py-1.5 text-xs" bind:value={host.ip} />
						</label>
						<label class="space-y-1 text-xs">
							<span style="color: var(--text-dim);">MAC</span>
							<input class="hc-input hc-mono w-full px-2.5 py-1.5 text-xs" bind:value={host.mac} />
						</label>
						<label class="space-y-1 text-xs">
							<span style="color: var(--text-dim);">OS</span>
							<select class="hc-input w-full px-2.5 py-1.5 text-xs" bind:value={host.os}>
								<option value="linux">linux</option>
								<option value="windows">windows</option>
							</select>
						</label>
						<label class="space-y-1 text-xs">
							<span style="color: var(--text-dim);">SSH User</span>
							<input class="hc-input hc-mono w-full px-2.5 py-1.5 text-xs" bind:value={host.ssh_user} />
						</label>
						<label class="space-y-1 text-xs">
							<span style="color: var(--text-dim);">SSH Port</span>
							<input
								type="number"
								class="hc-input hc-mono w-full px-2.5 py-1.5 text-xs"
								bind:value={host.ssh_port}
							/>
						</label>
						<div class="flex items-end justify-between gap-2">
							<label class="flex items-center gap-2 text-xs pb-1.5">
								<input type="checkbox" bind:checked={host.allow_power} />
								<span>Allow power</span>
							</label>
							<button
								type="button"
								class="hc-btn flex h-8 w-8 items-center justify-center border"
								style="border-color: var(--border-strong); color: var(--err);"
								onclick={() => removeHost(idx)}
								aria-label="Hapus host"
							>
								<Icon name="trash" size={14} />
							</button>
						</div>
					</div>
				{/each}
			</div>
		</section>

		<!-- Alerts -->
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<h2 class="hc-label mb-3 text-sm font-semibold">Alerts</h2>
			<div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Disk Threshold (%)</span>
					<input type="number" class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.alerts.disk_pct} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Temp Threshold (°C)</span>
					<input type="number" class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.alerts.temp_c} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Cooldown (detik)</span>
					<input type="number" class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.alerts.cooldown_s} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">ntfy Topic URL</span>
					<input class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.alerts.ntfy} placeholder="https://ntfy.sh/..." />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Telegram Bot Token</span>
					<input type="password" class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.alerts.telegram.token} />
				</label>
				<label class="space-y-1 text-xs">
					<span style="color: var(--text-muted);">Telegram Chat ID</span>
					<input class="hc-input hc-mono w-full px-3 py-2 text-sm" bind:value={draft.alerts.telegram.chat_id} />
				</label>
			</div>
		</section>

		<!-- Checks JSON -->
		<section class="hc-card {variant === 'b' ? 'p-3' : 'p-4'}">
			<h2 class="hc-label mb-2 text-sm font-semibold">Service Checks (JSON Array)</h2>
			<textarea
				rows="6"
				class="hc-input hc-mono w-full p-3 text-xs"
				bind:value={checksText}
				spellcheck="false"
			></textarea>
			{#if checksError}
				<p class="mt-1 text-xs" style="color: var(--err);">{checksError}</p>
			{/if}
		</section>

		<!-- Sticky Save Bar -->
		{#if dirty}
			<div class="fixed inset-x-0 bottom-16 z-30 mx-auto max-w-5xl px-4 md:bottom-4">
				<div
					class="hc-card flex flex-wrap items-center justify-between gap-2 px-4 py-3"
					style="border-color: var(--accent); background: var(--bg-elevated);"
				>
					<span class="text-sm font-medium">Ada perubahan belum disimpan.</span>
					<div class="flex gap-2">
						<button
							type="button"
							class="hc-btn flex items-center gap-1.5 border px-3 py-1.5 text-xs font-medium"
							style="border-color: var(--border-strong); color: var(--text);"
							onclick={resetDraft}
						>
							<Icon name="reset" size={13} /> Reset
						</button>
						<button
							type="button"
							class="hc-btn flex items-center gap-1.5 px-4 py-1.5 text-xs font-semibold"
							style="background: var(--accent); color: var(--accent-fg);"
							disabled={saving}
							onclick={handleSave}
						>
							<Icon name="save" size={13} /> {saving ? 'Menyimpan…' : 'Simpan Config'}
						</button>
					</div>
				</div>
			</div>
		{/if}
	</div>
{/if}
