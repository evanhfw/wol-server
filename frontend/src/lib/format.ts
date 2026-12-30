export function fmtUptime(s?: number | null): string {
	if (s == null || Number.isNaN(s)) return '—';
	const d = Math.floor(s / 86400);
	const h = Math.floor((s % 86400) / 3600);
	const m = Math.floor((s % 3600) / 60);
	if (d > 0) return `${d}h ${h}j`;
	if (h > 0) return `${h}j ${m}m`;
	return `${m}m`;
}

export function fmtAge(s?: number | null): string {
	if (s == null || s < 0) return '—';
	if (s < 60) return `${Math.round(s)}d`;
	if (s < 3600) return `${Math.round(s / 60)}m`;
	return `${Math.round(s / 3600)}j`;
}

export function fmtTime(ts?: number | null): string {
	if (!ts) return '—';
	return new Date(ts * 1000).toLocaleTimeString('id-ID', {
		hour: '2-digit',
		minute: '2-digit',
		second: '2-digit'
	});
}

export function fmtDateTime(ts?: number | null): string {
	if (!ts) return '—';
	return new Date(ts * 1000).toLocaleString('id-ID', {
		day: '2-digit',
		month: 'short',
		hour: '2-digit',
		minute: '2-digit'
	});
}

export function fmtPct(v?: number | null): string {
	if (v == null || Number.isNaN(v)) return '—';
	return `${v.toFixed(v < 10 ? 1 : 0)}%`;
}

export function fmtNum(v?: number | null, unit = ''): string {
	if (v == null || Number.isNaN(v)) return '—';
	return `${Number.isInteger(v) ? v : v.toFixed(1)}${unit}`;
}

export function sparklinePath(vals?: (number | null)[], width = 160, height = 34): string {
	if (!vals || vals.length < 2) return '';
	const nums = vals.filter((v): v is number => typeof v === 'number' && !Number.isNaN(v));
	if (nums.length < 2) return '';
	const min = Math.min(...nums);
	const max = Math.max(...nums);
	const span = max - min || 1;
	const step = width / Math.max(1, vals.length - 1);
	let d = '';
	vals.forEach((v, i) => {
		if (v == null || Number.isNaN(v)) return;
		const x = i * step;
		const y = height - 4 - ((v - min) / span) * (height - 8);
		d += `${d ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)} `;
	});
	return d.trim();
}
