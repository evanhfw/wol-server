<script lang="ts">
	export type IconName =
		| 'server'
		| 'cpu'
		| 'globe'
		| 'shield'
		| 'box'
		| 'calendar'
		| 'history'
		| 'list'
		| 'settings'
		| 'key'
		| 'sun'
		| 'moon'
		| 'refresh'
		| 'zap'
		| 'power'
		| 'sleep'
		| 'alert'
		| 'plus'
		| 'trash'
		| 'save'
		| 'reset'
		| 'close'
		| 'drive'
		| 'chevron-down'
		| 'chevron-up';

	interface Props {
		name: IconName;
		size?: number;
		stroke?: number;
		class?: string;
		style?: string;
	}

	let { name, size = 16, stroke = 1.75, class: cls = '', style = '' }: Props = $props();
</script>

<!-- Custom industrial vector set crafted for Split-Pane Cockpit (Layout B) -->
<svg
	width={size}
	height={size}
	viewBox="0 0 24 24"
	fill="none"
	stroke="currentColor"
	stroke-width={stroke}
	stroke-linecap="square"
	stroke-linejoin="miter"
	class="shrink-0 {cls}"
	{style}
	aria-hidden="true"
>
	{#if name === 'server'}
		<rect x="3" y="4" width="18" height="6" />
		<rect x="3" y="14" width="18" height="6" />
		<path d="M7 7h.01M10.5 7h4M7 17h.01M10.5 17h4" />
	{:else if name === 'cpu'}
		<rect x="6" y="6" width="12" height="12" />
		<rect x="9.5" y="9.5" width="5" height="5" />
		<path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3" />
	{:else if name === 'globe'}
		<polygon points="12 2.5 20 7.25 20 16.75 12 21.5 4 16.75 4 7.25" />
		<path d="M4 12h16M12 2.5c2.8 3 4.2 6.2 4.2 9.5S14.8 18.5 12 21.5M12 2.5C9.2 5.5 7.8 8.7 7.8 12s1.4 6.5 4.2 9.5" />
	{:else if name === 'shield'}
		<path d="M12 3l8 3.5v6c0 4.5-3.3 7.5-8 8.8-4.7-1.3-8-4.3-8-8.8v-6L12 3z" />
		<path d="M8.5 12l2.5 2.5 4.5-5" />
	{:else if name === 'box'}
		<polygon points="12 3 20 7.5 20 16.5 12 21 4 16.5 4 7.5" />
		<path d="M4 7.5L12 12l8-4.5M12 12v9" />
	{:else if name === 'calendar'}
		<rect x="3" y="5" width="18" height="16" />
		<path d="M3 10h18M8 3v4M16 3v4M12 14v3h2.5" />
	{:else if name === 'history'}
		<path d="M4 12a8 8 0 1 0 2.5-5.8L4 8.5" />
		<path d="M4 4.5v4h4M12 8v4.5l3 2" />
	{:else if name === 'list'}
		<path d="M4 6h3M10 6h10M4 12h3M10 12h10M4 18h3M10 18h10" />
	{:else if name === 'settings'}
		<polygon points="12 3 19.5 7.5 19.5 16.5 12 21 4.5 16.5 4.5 7.5" />
		<circle cx="12" cy="12" r="3" />
	{:else if name === 'key'}
		<rect x="3" y="8.5" width="7" height="7" />
		<path d="M10 12h11M17.5 12v3M21 12v2.5" />
	{:else if name === 'sun'}
		<rect x="8.5" y="8.5" width="7" height="7" />
		<path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.2 5.2l1.8 1.8M17 17l1.8 1.8M18.8 5.2L17 7M7 17l-1.8 1.8" />
	{:else if name === 'moon'}
		<path d="M20 14.5A8 8 0 0 1 9.5 4a8.2 8.2 0 1 0 10.5 10.5z" />
	{:else if name === 'refresh'}
		<path d="M20 11a8 8 0 0 0-13.7-5.7L4 7.5M4 3.5v4h4" />
		<path d="M4 13a8 8 0 0 0 13.7 5.7L20 16.5M20 20.5v-4h-4" />
	{:else if name === 'zap'}
		<polygon points="13 2.5 5 13 11 13 10.5 21.5 19 10.5 13 10.5" />
	{:else if name === 'power'}
		<path d="M12 3v8M6.5 6.8a7.8 7.8 0 1 0 11 0" />
	{:else if name === 'sleep'}
		<path d="M18.5 14A7 7 0 0 1 10 5.5 7 7 0 1 0 18.5 14z" />
		<path d="M15 5h4l-4 4h4" />
	{:else if name === 'alert'}
		<polygon points="12 3 21.5 20 2.5 20" />
		<path d="M12 9.5v5M12 17.5h.01" />
	{:else if name === 'plus'}
		<path d="M12 5v14M5 12h14" />
	{:else if name === 'trash'}
		<path d="M4 6.5h16M9 6.5V4h6v2.5M6.5 6.5L7.5 20h9l1-13.5M10 10.5v6M14 10.5v6" />
	{:else if name === 'save'}
		<path d="M5 3.5h11.5L20 7v13.5H5V3.5z" />
		<path d="M8.5 3.5V9h7V3.5M8 20.5v-6h8v6" />
	{:else if name === 'reset'}
		<path d="M4 10a8 8 0 1 1 2 6.5M4 5v5h5" />
	{:else if name === 'close'}
		<path d="M5 5l14 14M19 5L5 19" />
	{:else if name === 'drive'}
		<rect x="3" y="5" width="18" height="14" />
		<path d="M3 14h18M7 16.5h.01M10.5 16.5h6" />
	{:else if name === 'chevron-down'}
		<path d="M5 9l7 7 7-7" />
	{:else if name === 'chevron-up'}
		<path d="M5 15l7-7 7 7" />
	{/if}
</svg>
