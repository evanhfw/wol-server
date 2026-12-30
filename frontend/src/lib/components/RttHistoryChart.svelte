<script lang="ts">
	import { LineChart } from 'layerchart';
	import type { HistoryResponse } from '$lib/types';

	interface Props {
		history: HistoryResponse;
		height?: number;
	}

	let { history, height = 200 }: Props = $props();

	const PALETTE = ['var(--accent)', 'var(--ok)', 'var(--warn)', 'var(--err)'];

	const hostNames = $derived(Object.keys(history.hosts || {}));

	const series = $derived(
		hostNames.map((name, idx) => ({
			key: name,
			label: name,
			color: PALETTE[idx % PALETTE.length],
			data: (history.hosts[name] || [])
				.filter((b) => b.rtt != null)
				.map((b) => ({
					ts: new Date(b.ts * 1000),
					value: b.rtt as number
				}))
		}))
	);

	const hasData = $derived(series.some((s) => s.data.length >= 2));
</script>

{#if !hasData}
	<p class="py-4 text-center text-xs" style="color: var(--text-dim);">
		Belum cukup sampel RTT untuk menampilkan grafik garis.
	</p>
{:else}
	<div style="height: {height}px;" class="w-full text-[10px]">
		<LineChart
			x="ts"
			y="value"
			{series}
			legend
			props={{
				xAxis: { ticks: 5 },
				yAxis: { ticks: 4, format: (v: number) => `${v}ms` }
			}}
		/>
	</div>
{/if}
