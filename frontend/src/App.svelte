<script lang="ts">
  import { onMount } from 'svelte';
  import wordmark from './brand/turnix-logo-sticker.svg';
  import emblem from './brand/strigonix-icon.svg';
  import archive from './brand/strigonix-history.webp';
  import inspect from './brand/strigonix-inspect.webp';
  import CurrentPrice from './CurrentPrice.svelte';
  import PriceChart from './PriceChart.svelte';
  import {
    amount,
    dateLabel,
    dayMs,
    fiscalLabel,
    getCurrent,
    getHistory,
    historyStart,
    madridToday,
    PriceError,
    tariffs,
    taxUses,
    validate,
  } from './prices';
  import type { Current, Filters, Price, View } from './prices';
  import type { ChartMode, PriceKind } from './chart';
  import { loadTheme, saveTheme } from './theme';
  import type { Theme } from './theme';
  import { provinces } from './provinces';

  const today = madridToday();
  const defaults: Filters = {
    province: '',
    taxUse: 'non_fuel_or_stationary_engine',
    professionalPercent: '',
    tariff: '',
    from: new Date(Date.parse(today) - 89 * dayMs).toISOString().slice(0, 10),
    to: today,
  };
  type Result =
    | { view: 'current'; filters: Filters; data: Current }
    | { view: 'history'; filters: Filters; data: Price[] };

  const currentView = (): View =>
    window.location.hash === '#history' ? 'history' : 'current';
  let view = $state<View>(currentView());
  let filters = $state<Filters>({ ...defaults });
  let results = $state<Partial<Record<View, Result>>>({});
  let result = $derived(results[view]);
  let loading = $state(false);
  let error = $state('');
  let chartKind = $state<PriceKind>('net');
  let chartMode = $state<ChartMode>('steps');
  let theme = $state<Theme>(loadTheme());
  const themes = [
    { value: 'system', label: 'Sistema' },
    { value: 'light', label: 'Claro' },
    { value: 'dark', label: 'Oscuro' },
  ] as const;
  let retryUntil = $state(0);
  let clock = $state(Date.now());
  let remaining = $derived(Math.max(0, Math.ceil((retryUntil - clock) / 1000)));
  let pending: AbortController | undefined;
  let resultProvince = $derived(
    provinces.find((province) => province.code === result?.filters.province)
      ?.name,
  );

  onMount(() => {
    function hashChanged() {
      if (view === currentView()) return;
      pending?.abort();
      loading = false;
      error = '';
      view = currentView();
    }
    window.addEventListener('hashchange', hashChanged);
    return () => {
      window.removeEventListener('hashchange', hashChanged);
      pending?.abort();
    };
  });

  $effect(() => {
    if (!retryUntil) return;
    const timer = window.setInterval(() => {
      clock = Date.now();
      if (clock >= retryUntil) retryUntil = 0;
    }, 250);
    return () => window.clearInterval(timer);
  });

  function describeError(cause: unknown): string {
    if (!(cause instanceof PriceError))
      return 'No se pudo conectar con TURnix. Inténtalo de nuevo.';
    if (cause.status === 401)
      return 'El servicio de precios no ha autorizado la consulta.';
    if (cause.status === 422)
      return 'El servicio no acepta estos filtros. Revisa la provincia, el uso y las fechas.';
    if (cause.status === 429) return 'Se ha alcanzado el límite de consultas.';
    return 'Los datos de precios no están disponibles ahora mismo.';
  }

  async function search(event: SubmitEvent) {
    event.preventDefault();
    if (loading || Date.now() < retryUntil) return;
    const submitted = { ...filters };
    const message = validate(submitted, view);
    if (message) {
      error = message;
      return;
    }
    const active = view;
    const controller = new AbortController();
    pending = controller;
    error = '';
    loading = true;
    try {
      const next: Result =
        active === 'current'
          ? {
              view: active,
              filters: submitted,
              data: await getCurrent(submitted, controller.signal),
            }
          : {
              view: active,
              filters: submitted,
              data: await getHistory(submitted, controller.signal),
            };
      if (!controller.signal.aborted) {
        results[active] = next;
      }
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (
        cause instanceof PriceError &&
        cause.status === 429 &&
        cause.retryAfter !== null
      ) {
        clock = Date.now();
        retryUntil = clock + cause.retryAfter * 1000;
      }
      error = describeError(cause);
    } finally {
      if (pending === controller) {
        pending = undefined;
        loading = false;
      }
    }
  }

  function validity(price: Price): string {
    return price.valid_until
      ? `Hasta el ${dateLabel(price.valid_until)}, excluido`
      : 'Sin fin publicado';
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_tabindex (The scroll region needs keyboard focus.) -->
<div
  class="page-scroll"
  role="region"
  aria-label="Contenido de la página"
  tabindex="0"
>
  <header class="site-header">
    <div class="shell header-content">
      <a href="#current" class="brand" aria-label="TURnix, precios actuales">
        <img class="brand-icon" src={emblem} width="36" height="36" alt="" />
        <img
          class="brand-wordmark"
          src={wordmark}
          width="128"
          height="44"
          alt=""
        />
      </a>
      <div class="header-actions">
        <a class="api-link" href="/docs"
          >Documentación del API <span aria-hidden="true">↗</span></a
        >
        <div
          class="switch theme-switch"
          role="group"
          aria-label="Tema de color"
        >
          {#each themes as option (option.value)}
            <button
              type="button"
              aria-pressed={theme === option.value}
              onclick={() => {
                theme = option.value;
                saveTheme(theme);
              }}>{option.label}</button
            >
          {/each}
        </div>
      </div>
    </div>
  </header>

  <main class="shell">
    <section class="intro" aria-labelledby="page-title">
      <h1 id="page-title">Precios del <em>gas TUR</em></h1>
      <p>
        Consulta las tarifas reguladas de gas natural en España y su evolución a
        partir de los datos oficiales del BOE.
      </p>
    </section>

    <div class="workspace">
      <aside class="panel filter" aria-labelledby="filter-title">
        <h2 id="filter-title">Consulta de precios</h2>
        <nav aria-label="Tipo de consulta" class="switch view-switch">
          <a
            href="#current"
            aria-current={view === 'current' ? 'page' : undefined}>Actuales</a
          >
          <a
            href="#history"
            aria-current={view === 'history' ? 'page' : undefined}>Histórico</a
          >
        </nav>
        <form onsubmit={search} novalidate>
          <label for="province">Provincia</label>
          <select id="province" bind:value={filters.province} required>
            <option value="" disabled>Selecciona una provincia</option>
            {#each provinces as province (province.code)}
              <option value={province.code}>{province.name}</option>
            {/each}
          </select>

          <label for="tax-use">Uso fiscal</label>
          <select id="tax-use" bind:value={filters.taxUse}>
            {#each Object.entries(taxUses) as [key, label] (key)}
              <option value={key}>{label}</option>
            {/each}
          </select>
          {#if filters.taxUse === 'mixed_professional_other'}
            <label for="professional-percent"
              >Uso profesional (%) <small>Opcional</small></label
            >
            <input
              id="professional-percent"
              inputmode="decimal"
              bind:value={filters.professionalPercent}
              placeholder="0–100"
              aria-describedby="mixed-help"
            />
            <p id="mixed-help" class="help">
              Si dejas el porcentaje vacío, verás los importes sin impuestos.
            </p>
          {/if}
          {#if view === 'history'}
            <label for="tariff">Tarifa</label>
            <select id="tariff" bind:value={filters.tariff}>
              <option value="">Todas las tarifas</option>
              {#each tariffs as tariff (tariff)}
                <option value={tariff}>{tariff}</option>
              {/each}
            </select>
            <div class="date-fields">
              <div>
                <label for="from">Desde</label><input
                  id="from"
                  type="date"
                  min={historyStart}
                  bind:value={filters.from}
                  required
                />
              </div>
              <div>
                <label for="to">Hasta</label><input
                  id="to"
                  type="date"
                  min={historyStart}
                  bind:value={filters.to}
                  required
                />
              </div>
            </div>
            <button
              class="range-shortcut"
              type="button"
              onclick={() => {
                filters.from = historyStart;
                filters.to = madridToday();
              }}>Seleccionar todo el histórico</button
            >
          {/if}
          <button
            class="submit"
            type="submit"
            disabled={loading || remaining > 0}
          >
            {loading ? 'Consultando…' : 'Consultar precios'}
            <span aria-hidden="true">→</span>
          </button>
          {#if error}
            <p class="notice warning" role="alert">
              {error}{#if remaining > 0}
                Vuelve a intentarlo en {remaining} s.{/if}
            </p>
          {/if}
        </form>
      </aside>

      <section
        class="results"
        aria-labelledby="results-title"
        aria-busy={loading}
      >
        <div class="results-header">
          <div>
            <h2 id="results-title">
              {view === 'current' ? 'Precios actuales' : 'Histórico de precios'}
            </h2>
            {#if result}
              <p>
                {resultProvince} · {taxUses[
                  result.filters.taxUse
                ]}{#if result.filters.taxUse === 'mixed_professional_other' && result.filters.professionalPercent.trim()}
                  · {result.filters.professionalPercent.trim()} % profesional{/if}
              </p>
            {/if}
          </div>
          {#if result}
            <span class="period"
              >{result.view === 'current'
                ? dateLabel(result.data.as_of)
                : `${dateLabel(result.filters.from)} – ${dateLabel(result.filters.to)}`}</span
            >
          {/if}
        </div>
        {#if loading}
          <p class="panel message" role="status">
            Cargando {view === 'current'
              ? 'precios actuales'
              : 'intervalos históricos'}…
          </p>
        {:else if !result}
          <div class="panel empty">
            <img class="empty-art" src={inspect} alt="" />
            <h3>Consulta las tarifas de tu provincia</h3>
            <p>
              Elige la provincia y el uso fiscal para ver los importes y sus
              fechas de vigencia.
            </p>
          </div>
        {:else if result.view === 'current'}
          {#if result.data.validity_status === 'expired'}
            <p class="notice warning">
              La vigencia de estos precios ha terminado. Son los últimos
              publicados disponibles.
            </p>
          {:else if result.data.validity_status === 'open_ended'}
            <p class="notice">
              La última tarifa publicada no tiene fecha de fin.
            </p>
          {/if}
          {#if result.data.prices.length}
            <div class="tariff-cards">
              {#each result.data.prices as price (price.tariff)}
                <article class="panel tariff-card">
                  <h3>{price.tariff}</h3>
                  <dl class="terms">
                    {#each [{ label: 'Término fijo', unit: '€/cliente/mes', value: price.fixed }, { label: 'Término variable', unit: '€/kWh', value: price.variable }] as term (term.label)}
                      <div class="term">
                        <dt>{term.label} <small>{term.unit}</small></dt>
                        <dd>
                          <CurrentPrice
                            value={term.value.net}
                            unit={term.unit}
                          />
                          <span>sin impuestos</span>
                        </dd>
                        <dd>
                          <CurrentPrice
                            value={term.value.gross}
                            unit={term.unit}
                          />
                          <span>con impuestos</span>
                        </dd>
                      </div>
                    {/each}
                  </dl>
                  <div class="card-note">
                    <p>{fiscalLabel(price.gross_status)}</p>
                    <p>
                      Desde el {dateLabel(price.valid_from)}<br />{validity(
                        price,
                      )}
                    </p>
                    <a
                      href={price.source.html_url}
                      target="_blank"
                      rel="noreferrer"
                      >{price.source.boe_id}
                      <span aria-hidden="true">↗</span></a
                    >
                  </div>
                </article>
              {/each}
            </div>
          {:else}
            <p class="panel message">No hay tarifas para esta consulta.</p>
          {/if}
        {:else if result.data.length}
          <div class="panel history">
            <div class="history-heading">
              <h3>Evolución de precios</h3>
              <img class="history-art" src={archive} alt="" />
            </div>
            <div class="chart-controls">
              <div class="switch" role="group" aria-label="Tipo de gráfico">
                <button
                  type="button"
                  aria-pressed={chartMode === 'steps'}
                  onclick={() => (chartMode = 'steps')}>Escalones</button
                >
                <button
                  type="button"
                  aria-pressed={chartMode === 'heatmap'}
                  onclick={() => (chartMode = 'heatmap')}>Mapa de calor</button
                >
              </div>
              <div
                class="switch"
                role="group"
                aria-label="Importes del gráfico"
              >
                <button
                  type="button"
                  aria-pressed={chartKind === 'net'}
                  onclick={() => (chartKind = 'net')}>Sin impuestos</button
                >
                <button
                  type="button"
                  aria-pressed={chartKind === 'gross'}
                  onclick={() => (chartKind = 'gross')}>Con impuestos</button
                >
              </div>
            </div>
            <div class="charts">
              <PriceChart
                prices={result.data}
                from={result.filters.from}
                to={result.filters.to}
                {today}
                term="fixed"
                kind={chartKind}
                mode={chartMode}
              />
              <PriceChart
                prices={result.data}
                from={result.filters.from}
                to={result.filters.to}
                {today}
                term="variable"
                kind={chartKind}
                mode={chartMode}
              />
            </div>
            <p class="help">
              Selecciona {chartMode === 'heatmap' ? 'un día' : 'un tramo'} para ver
              el precio exacto. Los huecos indican importes sin publicar o verificar.
            </p>
          </div>
          <div class="panel history">
            <h3>Detalle de intervalos</h3>
            <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users must be able to scroll this region.) -->
            <div
              class="table-scroll"
              tabindex="0"
              role="group"
              aria-label="Tabla de precios desplazable"
            >
              <table>
                <caption
                  >{result.data.length} registros · El día de fin queda fuera del
                  periodo.</caption
                >
                <thead
                  ><tr>
                    <th scope="col">Tarifa</th><th scope="col">Vigencia</th><th
                      scope="col">Fijo · €/cliente/mes</th
                    >
                    <th scope="col">Variable · €/kWh</th><th scope="col"
                      >Fiscalidad y fuente</th
                    >
                  </tr></thead
                >
                <tbody>
                  {#each result.data as price (`${price.tariff}-${price.valid_from}-${price.source.boe_id}`)}
                    <tr>
                      <th scope="row">{price.tariff}</th>
                      <td
                        >{dateLabel(price.valid_from)}<br /><span
                          >{validity(price)}</span
                        ></td
                      >
                      <td
                        >{amount(price.fixed.net)} <span>sin impuestos</span><br
                        />{amount(price.fixed.gross)}
                        <span>con impuestos</span></td
                      >
                      <td
                        >{amount(price.variable.net)}
                        <span>sin impuestos</span><br />{amount(
                          price.variable.gross,
                        )} <span>con impuestos</span></td
                      >
                      <td
                        >{fiscalLabel(price.gross_status)}<br /><a
                          href={price.source.html_url}
                          target="_blank"
                          rel="noreferrer"
                          >{price.source.boe_id}
                          <span aria-hidden="true">↗</span></a
                        ></td
                      >
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
          </div>
        {:else}
          <p class="panel message">
            No hay precios registrados para el intervalo y la tarifa
            seleccionados.
          </p>
        {/if}
      </section>
    </div>
  </main>
</div>

<footer class="site-footer">
  <div class="shell footer-content">
    <span
      >TURnix <span aria-hidden="true">·</span> Tarifas reguladas de gas natural</span
    >
    <a href="https://www.boe.es/" target="_blank" rel="noreferrer"
      >Boletín Oficial del Estado <span aria-hidden="true">↗</span></a
    >
  </div>
</footer>
