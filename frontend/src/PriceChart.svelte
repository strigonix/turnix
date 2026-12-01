<script lang="ts">
  import { heatScale, segmentsFor, timelineTicks } from './chart';
  import type { ChartMode, PriceKind, Segment, Term } from './chart';
  import PriceHeatmap from './PriceHeatmap.svelte';
  import { amount, dateLabel, dayMs, tariffs } from './prices';
  import type { Price } from './prices';

  let {
    prices,
    from,
    to,
    today,
    term,
    kind,
    mode,
  }: {
    prices: Price[];
    from: string;
    to: string;
    today: string;
    term: Term;
    kind: PriceKind;
    mode: ChartMode;
  } = $props();

  const title = $derived(
    term === 'fixed' ? 'Término fijo' : 'Término variable',
  );
  const unit = $derived(term === 'fixed' ? '€/cliente/mes' : '€/kWh');
  const segments = $derived(segmentsFor(prices, from, to, today, term, kind));
  const rows = $derived(
    tariffs
      .filter((tariff) => prices.some((price) => price.tariff === tariff))
      .map((tariff) => ({
        tariff,
        segments: segments
          .filter((segment) => segment.tariff === tariff)
          .sort((a, b) => a.from - b.from),
      })),
  );
  const years = $derived.by(() => {
    const first = Number(from.slice(0, 4));
    const last = Number(to.slice(0, 4));
    return Array.from(
      { length: last - first + 1 },
      (_, index) => first + index,
    );
  });
  const minimum = $derived(
    Math.min(...segments.map(({ value }) => Number(value))),
  );
  const maximum = $derived(
    Math.max(...segments.map(({ value }) => Number(value))),
  );
  const tickFormatter = $derived(
    new Intl.NumberFormat('es-ES', {
      maximumFractionDigits: term === 'fixed' ? 2 : 5,
    }),
  );

  const domain = $derived.by(() => {
    if (!segments.length) return { ticks: [], low: 0, high: 1 };
    const padding =
      (maximum - minimum ||
        Math.max(Math.abs(maximum), term === 'fixed' ? 0.01 : 0.001)) * 0.08;
    const bottom =
      minimum >= 0 ? Math.max(0, minimum - padding) : minimum - padding;
    const top = maximum + padding;
    const interval = (top - bottom) / 4;
    const magnitude = 10 ** Math.floor(Math.log10(interval));
    const step =
      ([1, 2, 2.5, 5, 10].find(
        (candidate) => candidate >= interval / magnitude,
      ) ?? 10) * magnitude;
    const first = Math.floor(bottom / step);
    const last = Math.ceil(top / step);
    return {
      low: first * step,
      high: last * step,
      ticks: Array.from(
        { length: last - first + 1 },
        (_, index) => (first + index) * step,
      ),
    };
  });

  const start = $derived(Date.parse(from));
  const span = $derived(Date.parse(to) + dayMs - start);
  const ticks = $derived(timelineTicks(from, to));
  const x = (date: number) => ((date - start) / span) * 100;
  const y = (value: number) =>
    (100 * (domain.high - value)) / (domain.high - domain.low);
  const scale = $derived(
    heatScale(mode === 'heatmap' ? segments.map(({ value }) => value) : []),
  );

  let inspected = $state.raw<{
    segment: Segment;
    day?: number;
    mode: ChartMode;
  }>();
  const latest = $derived(
    segments.reduce<Segment | undefined>(
      (previous, segment) =>
        !previous || segment.from > previous.from ? segment : previous,
      undefined,
    ),
  );
  const current = $derived(
    inspected && inspected.mode === mode && segments.includes(inspected.segment)
      ? inspected
      : latest && { segment: latest, day: undefined },
  );
  const inspect = (segment: Segment, day?: number) => {
    inspected = { segment, day, mode };
  };

  function period(segment: Segment) {
    const first = dateLabel(new Date(segment.from).toISOString());
    const last = dateLabel(new Date(segment.until - dayMs).toISOString());
    return first === last ? first : `${first} – ${last}`;
  }

  function stepPath(series: Segment[]) {
    return series
      .map((segment, index) => {
        const height = 2 * y(Number(segment.value));
        const previous = series[index - 1];
        const start =
          previous?.until === segment.from
            ? `V${height}`
            : `M${10 * x(segment.from)},${height}`;
        return `${start}H${10 * x(segment.until)}`;
      })
      .join(' ');
  }

  function moveFocus(event: KeyboardEvent) {
    const target = event.currentTarget as HTMLButtonElement;
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    const buttons = Array.from(
      target.closest('.step-plot')?.querySelectorAll('button') ?? [],
    );
    const index = buttons.indexOf(target);
    const next =
      event.key === 'Home'
        ? 0
        : event.key === 'End'
          ? buttons.length - 1
          : index + (event.key === 'ArrowLeft' ? -1 : 1);
    event.preventDefault();
    buttons[next]?.focus();
  }
</script>

<figure class="chart">
  <figcaption><strong>{title}</strong><span>{unit}</span></figcaption>
  <div class="chart-detail">
    {#if current}
      <strong>{amount(current.segment.value)} <small>{unit}</small></strong>
      <span
        >{current.segment.tariff} · {current.day === undefined
          ? period(current.segment)
          : dateLabel(new Date(current.day).toISOString())}</span
      >
    {:else}
      <span
        >No hay importes {kind === 'gross' ? 'con impuestos' : 'sin impuestos'} para
        estas fechas.</span
      >
    {/if}
  </div>
  {#if mode === 'heatmap'}
    <div class="heatmap-legend">
      <span class="heatmap-missing"
        ><i class="heatmap-cell" aria-hidden="true"></i> Sin datos</span
      >
      {#if scale.bands.length}
        <ul class="heatmap-scale" aria-label={`Tramos de precio en ${unit}`}>
          {#each scale.bands as band (band.level)}
            <li>
              <i
                class="heatmap-cell"
                style:--cell-color={`var(--heat-${band.level})`}
                aria-hidden="true"
              ></i>
              <span>{band.label} <small>{unit}</small></span>
            </li>
          {/each}
        </ul>
      {/if}
    </div>
    <div
      class="heatmap"
      role="group"
      aria-label={`Evolución del ${title.toLowerCase()} en ${unit}`}
    >
      {#each years as year (year)}
        <section class="heatmap-year" aria-label={String(year)}>
          <h4>{year}</h4>
          {#each rows as row (row.tariff)}
            <PriceHeatmap
              {year}
              {from}
              {to}
              tariff={row.tariff}
              segments={row.segments}
              level={scale.level}
              {unit}
              {inspect}
            />
          {/each}
        </section>
      {/each}
    </div>
  {:else if segments.length}
    <div
      class="step-chart"
      role="group"
      aria-label={`Evolución del ${title.toLowerCase()} en ${unit}`}
    >
      <div class="step-labels" aria-hidden="true">
        {#each domain.ticks as tick (tick)}
          <span style:top={`${y(tick)}%`}>{tickFormatter.format(tick)}</span>
        {/each}
      </div>
      <div class="step-plot">
        <svg
          viewBox="0 0 1000 200"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          {#each domain.ticks as tick (tick)}
            <line
              x1="0"
              x2="1000"
              y1={2 * y(tick)}
              y2={2 * y(tick)}
              class="step-grid"
            />
          {/each}
          {#each rows as row (row.tariff)}
            <path
              d={stepPath(row.segments)}
              class="step-line"
              data-tariff={row.tariff}
            />
          {/each}
        </svg>
        {#each rows as row (row.tariff)}
          {#each row.segments as segment (segment)}
            <button
              type="button"
              class="step-target"
              data-tariff={segment.tariff}
              class:active={current?.segment === segment}
              style:left={`${x(segment.from)}%`}
              style:width={`${x(segment.until) - x(segment.from)}%`}
              style:top={`${y(Number(segment.value))}%`}
              tabindex={current?.segment === segment ? 0 : -1}
              aria-label={`${segment.tariff}, ${amount(segment.value)} ${unit}, ${period(segment)}`}
              onfocus={() => inspect(segment)}
              onpointerenter={(event) => {
                if (event.pointerType === 'mouse') inspect(segment);
              }}
              onclick={() => inspect(segment)}
              onkeydown={moveFocus}
            ></button>
          {/each}
        {/each}
      </div>
      <div class="step-axis" aria-hidden="true">
        {#each ticks as tick (tick.position)}
          <span
            class:start={tick.position === 0}
            class:end={tick.position === 100}
            class:intermediate={tick.position === 25 || tick.position === 75}
            style:left={`${tick.position}%`}>{tick.label}</span
          >
        {/each}
      </div>
      <ul class="step-legend" aria-label="Tarifas">
        {#each rows as row (row.tariff)}
          {#if row.segments.length}
            <li data-tariff={row.tariff}>
              <i aria-hidden="true"></i>{row.tariff}
            </li>
          {/if}
        {/each}
      </ul>
    </div>
  {/if}
</figure>
