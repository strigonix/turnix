<script lang="ts">
  import type { Segment } from './chart';
  import { amount, dateLabel, dayMs } from './prices';
  import type { Tariff } from './prices';

  let {
    year,
    from,
    to,
    tariff,
    segments,
    level,
    unit,
    inspect,
  }: {
    year: number;
    from: string;
    to: string;
    tariff: Tariff;
    segments: Segment[];
    level: (value: string) => number;
    unit: string;
    inspect: (segment: Segment, day: number) => void;
  } = $props();

  const monthName = new Intl.DateTimeFormat('es-ES', {
    month: 'short',
    timeZone: 'UTC',
  });
  const weekdays = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];
  const narrowWeeks = 14;
  const start = $derived(Math.max(Date.UTC(year, 0, 1), Date.parse(from)));
  const end = $derived(
    Math.min(Date.UTC(year + 1, 0, 1) - dayMs, Date.parse(to)),
  );
  const offset = $derived((new Date(start).getUTCDay() + 6) % 7);
  const days = $derived((end - start) / dayMs + 1);
  const weeks = $derived(Math.ceil((offset + days) / 7));
  const blocks = $derived(
    Array.from({ length: Math.ceil(weeks / narrowWeeks) }, (_, index) => index),
  );

  const cells = $derived.by(() => {
    let index = 0;
    return Array.from({ length: days }, (_, day) => {
      const time = start + day * dayMs;
      while (segments[index] && segments[index].until <= time) index++;
      const segment =
        segments[index]?.from <= time ? segments[index] : undefined;
      const week = Math.floor((offset + day) / 7);
      return {
        time,
        segment,
        week,
        weekday: ((offset + day) % 7) + 2,
        block: Math.floor(week / narrowWeeks),
        narrowColumn: (week % narrowWeeks) + 2,
      };
    });
  });

  const monthLabels = $derived.by(() => {
    const wide: { week: number; label: string }[] = [];
    const narrow: { week: number; block: number; label: string }[] = [];
    function addLabel<T extends { week: number; label: string }>(
      labels: T[],
      entry: T,
    ) {
      const previous = labels.at(-1);
      if (previous && entry.week - previous.week < 2) {
        previous.label += '/' + entry.label;
      } else {
        labels.push(entry);
      }
    }
    for (const [index, cell] of cells.entries()) {
      const date = new Date(cell.time);
      const label = monthName.format(date);
      const firstOfMonth = date.getUTCDate() === 1;
      const firstOfBlock = index === 0 || cells[index - 1].block !== cell.block;
      if (index === 0 || firstOfMonth)
        addLabel(wide, { week: cell.week, label });
      if (firstOfBlock)
        narrow.push({ week: cell.week, block: cell.block, label });
      else if (firstOfMonth)
        addLabel(narrow, { week: cell.week, block: cell.block, label });
    }
    return { wide, narrow };
  });
  let focused = $state<number>();
  const tabDay = $derived(
    cells.find((cell) => cell.segment && cell.time === focused)?.time ??
      cells.find((cell) => cell.segment)?.time,
  );
  let calendar: HTMLDivElement;

  function navigate(event: KeyboardEvent, time: number) {
    const increments: Record<string, number> = {
      ArrowLeft: -7,
      ArrowRight: 7,
      ArrowUp: -1,
      ArrowDown: 1,
    };
    const increment = increments[event.key];
    if (!increment) return;
    event.preventDefault();
    for (
      let day = time + increment * dayMs;
      day >= start && day < start + days * dayMs;
      day += increment * dayMs
    ) {
      const button = calendar.querySelector<HTMLButtonElement>(
        `button[data-day="${day}"]`,
      );
      if (button) {
        button.focus();
        break;
      }
    }
  }
</script>

<div class="heatmap-tariff">
  <strong>{tariff}</strong>
  <div
    class="heatmap-sheet"
    role="group"
    aria-label={`Calendario de ${tariff} en ${year}`}
    style:--weeks={weeks}
    style:--blocks={blocks.length}
    style:--narrow-weeks={Math.min(weeks, narrowWeeks)}
    bind:this={calendar}
  >
    {#each blocks as block (block)}
      {#each weekdays as day, index (day)}
        {#if index % 2 === 0}
          <span
            class="heatmap-weekday"
            class:heatmap-narrow-only={block > 0}
            style:--row={index + 2}
            style:--narrow-row={block * 9 + index + 2}
            aria-hidden="true">{day}</span
          >
        {/if}
      {/each}
    {/each}
    {#each monthLabels.wide as month (month.week)}
      <span
        class="heatmap-month heatmap-wide-only"
        style:--column={month.week + 2}
        aria-hidden="true">{month.label}</span
      >
    {/each}
    {#each monthLabels.narrow as month (month.week)}
      <span
        class="heatmap-month heatmap-narrow-only"
        style:--narrow-column={(month.week % narrowWeeks) + 2}
        style:--narrow-row={month.block * 9 + 1}
        aria-hidden="true">{month.label}</span
      >
    {/each}
    {#each cells as cell (cell.time)}
      {#if cell.segment}
        {@const segment = cell.segment}
        <button
          type="button"
          class="heatmap-cell"
          style:--row={cell.weekday}
          style:--column={cell.week + 2}
          style:--narrow-row={cell.block * 9 + cell.weekday}
          style:--narrow-column={cell.narrowColumn}
          style:--cell-color={`var(--heat-${level(segment.value)})`}
          data-day={cell.time}
          tabindex={tabDay === cell.time ? 0 : -1}
          aria-label={`${dateLabel(new Date(cell.time).toISOString())} · ${amount(segment.value)} ${unit}`}
          onfocus={() => {
            focused = cell.time;
            inspect(segment, cell.time);
          }}
          onpointerenter={(event) => {
            if (
              event.pointerType === 'mouse' &&
              window.matchMedia('(hover: hover)').matches
            ) {
              inspect(segment, cell.time);
            }
          }}
          onclick={() => inspect(segment, cell.time)}
          onkeydown={(event) => navigate(event, cell.time)}
        ></button>
      {:else}
        <span
          class="heatmap-cell"
          style:--row={cell.weekday}
          style:--column={cell.week + 2}
          style:--narrow-row={cell.block * 9 + cell.weekday}
          style:--narrow-column={cell.narrowColumn}
          aria-hidden="true"
        ></span>
      {/if}
    {/each}
  </div>
</div>
