<script lang="ts">
	import { BarChart } from 'layerchart';
	import type { PiholeInfo } from '$lib/types';

	interface Props {
		history: NonNullable<PiholeInfo['history']>;
		height?: number;
	}

	let { history, height = 180 }: Props = $props();

	const chartData = $derived(
		history.slice(-24).map((p) => {
			const total = p.total ?? 0;
			const blocked = p.blocked ?? 0;
			const dt = new Date(p.ts * 1000);
			return {
				label: dt.toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit' }),
				allowed: Math.max(0, total - blocked),
				blocked
			};
		})
	);
</script>

{#if chartData.length < 2}
	<p class="py-4 text-center text-xs" style="color: var(--text-dim);">
		Belum cukup histori Pi-hole untuk grafik.
	</p>
{:else}
	<div style="height: {height}px;" class="w-full text-[10px]">
		<BarChart
			data={chartData}
			x="label"
			seriesLayout="stack"
			series={[
				{ key: 'allowed', label: 'Allowed', color: 'var(--accent)' },
				{ key: 'blocked', label: 'Blocked', color: 'var(--ok)' }
			]}
			legend
			props={{
				xAxis: { ticks: Math.min(6, chartData.length) },
				yAxis: { ticks: 4 }
			}}
		/>
	</div>
{/if}
