/** Tactile macOS-style stepped and continuous sliders for direct manipulation (effort, approval, zoom, pen width). */
import type { CSSProperties } from 'react'

export type StepOption = {
  value: string
  label: string
  disabled?: boolean
  tone?: 'default' | 'ok' | 'warn' | 'danger'
}

const TONE_COLOR: Record<NonNullable<StepOption['tone']>, string> = {
  default: 'var(--color-accent)',
  ok: 'var(--color-ok)',
  warn: 'var(--color-warn)',
  danger: 'var(--color-danger)',
}

const TONE_TEXT: Record<NonNullable<StepOption['tone']>, string> = {
  default: 'text-accent',
  ok: 'text-ok',
  warn: 'text-warn',
  danger: 'text-danger',
}

/** Discrete stepped slider with clickable tick labels and live value pill. */
export function StepSlider({
  ariaLabel,
  title,
  prefix,
  options,
  value,
  onChange,
  compact = false,
}: {
  ariaLabel: string
  title?: string
  prefix?: string
  options: StepOption[]
  value: string
  onChange: (value: string) => void
  compact?: boolean
}) {
  const index = Math.max(0, options.findIndex((opt) => opt.value === value))
  const current = options[index] ?? options[0]
  const maxEnabled = options.reduce((acc, opt, idx) => (!opt.disabled ? idx : acc), 0)
  const pct = options.length > 1 ? (index / (options.length - 1)) * 100 : 0
  const tone = current?.tone ?? 'default'
  const style = { '--slider-pct': `${pct}%`, '--slider-fill': TONE_COLOR[tone] } as CSSProperties

  function selectIndex(next: number) {
    const clamped = Math.max(0, Math.min(maxEnabled, next))
    const target = options[clamped]
    if (target && !target.disabled && target.value !== value) onChange(target.value)
  }

  return (
    <div
      data-swipe-ignore="true"
      title={title}
      className={`inline-flex shrink-0 items-center gap-2 rounded-xl border border-border bg-bg/90 ${compact ? 'px-2 py-1 text-[11px]' : 'px-2.5 py-1 text-xs'}`}
    >
      {prefix && <span className="shrink-0 text-muted">{prefix}</span>}
      <div className="flex flex-col gap-0.5">
        <div className="flex items-center gap-1.5">
          <input
            type="range"
            aria-label={ariaLabel}
            aria-valuetext={current?.label ?? value}
            min={0}
            max={Math.max(0, options.length - 1)}
            step={1}
            value={index}
            style={style}
            onChange={(event) => selectIndex(Number(event.target.value))}
            className={`ui-slider ${compact ? 'w-20' : 'w-full min-w-28'}`}
          />
          {compact && (
            <span className={`min-w-9 shrink-0 text-right font-medium ${TONE_TEXT[tone]}`}>
              {current?.label}
            </span>
          )}
        </div>
        {!compact && (
          <div className="flex justify-between gap-1.5 text-[10px] leading-tight">
            {options.map((opt, idx) => (
              <button
                key={opt.value || '__default'}
                type="button"
                disabled={opt.disabled}
                onClick={() => selectIndex(idx)}
                className={`rounded px-0.5 transition-colors disabled:cursor-not-allowed disabled:opacity-35 ${
                  idx === index ? `font-semibold ${TONE_TEXT[tone]}` : 'text-muted hover:text-fg'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

/** Continuous range slider with live numeric readout and optional dot preview (e.g. pen width, zoom). */
export function RangeSlider({
  ariaLabel,
  title,
  min,
  max,
  step,
  value,
  defaultValue,
  format,
  dotColor,
  onChange,
  widthClass = 'w-20 sm:w-24',
}: {
  ariaLabel: string
  title?: string
  min: number
  max: number
  step: number
  value: number
  defaultValue?: number
  format: (value: number) => string
  dotColor?: string
  onChange: (value: number) => void
  widthClass?: string
}) {
  const pct = max > min ? ((value - min) / (max - min)) * 100 : 0
  const style = { '--slider-pct': `${Math.max(0, Math.min(100, pct))}%` } as CSSProperties

  return (
    <div
      data-swipe-ignore="true"
      title={title}
      className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-border bg-bg px-2 py-1 text-xs"
    >
      {dotColor && (
        <span className="flex size-4 shrink-0 items-center justify-center" aria-hidden>
          <span
            className="block rounded-full"
            style={{
              width: `${Math.max(3, Math.min(14, value))}px`,
              height: `${Math.max(3, Math.min(14, value))}px`,
              backgroundColor: dotColor,
            }}
          />
        </span>
      )}
      <input
        type="range"
        aria-label={ariaLabel}
        aria-valuetext={format(value)}
        min={min}
        max={max}
        step={step}
        value={value}
        style={style}
        onChange={(event) => onChange(Number(event.target.value))}
        className={`ui-slider ${widthClass}`}
      />
      <button
        type="button"
        onDoubleClick={() => { if (defaultValue !== undefined) onChange(defaultValue) }}
        onClick={() => { if (defaultValue !== undefined) onChange(defaultValue) }}
        title={defaultValue !== undefined ? 'クリックで標準値に戻す' : undefined}
        className="min-w-9 shrink-0 text-right tabular-nums text-muted hover:text-fg"
      >
        {format(value)}
      </button>
    </div>
  )
}
