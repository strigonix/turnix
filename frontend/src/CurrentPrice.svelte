<script lang="ts">
  import { amount, currentAmount } from './prices';

  let { value, unit }: { value: string | null; unit: string } = $props();
  const tooltipId = $props.id();
  let dismissed = $state(false);
</script>

<svelte:window
  onkeydown={(event) => {
    if (event.key === 'Escape') dismissed = true;
  }}
/>

{#if value === null}
  <strong>{currentAmount(value)}</strong>
{:else}
  <span class="price-detail" class:dismissed>
    <button
      type="button"
      aria-describedby={tooltipId}
      onfocus={() => (dismissed = false)}
      onpointerenter={() => (dismissed = false)}>{currentAmount(value)}</button
    >
    <span class="price-tooltip" role="tooltip" id={tooltipId}>
      <strong>{amount(value)}</strong>
      {unit}
    </span>
  </span>
{/if}

<style>
  .price-detail {
    position: relative;
    display: inline-block;
    color: var(--text);
  }
  button {
    appearance: none;
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font-size: 0.97rem;
    font-weight: 700;
    cursor: help;
    text-decoration: underline dotted var(--muted);
    text-underline-offset: 0.2em;
  }
  .price-tooltip {
    display: none;
    position: absolute;
    inset-block-end: 100%;
    inset-inline-start: -0.25rem;
    z-index: 2;
    width: max-content;
    max-width: min(15rem, calc(100vw - 4rem));
    padding: 0.45rem 0.65rem;
    border: 1px solid var(--active-line);
    border-radius: 0.55rem;
    background: var(--active-bg);
    color: var(--active-text);
    font-size: 0.82rem;
    line-height: 1.45;
    box-shadow: 0 4px 12px rgb(0 0 0 / 18%);
  }
  .price-tooltip strong {
    font-size: 1rem;
  }
  .price-detail:not(.dismissed):is(:hover, :has(button:focus-visible))
    .price-tooltip {
    display: block;
  }
</style>
