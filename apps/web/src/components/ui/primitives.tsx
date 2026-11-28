import { cva, type VariantProps } from "class-variance-authority";
import {
  forwardRef,
  type HTMLAttributes,
  type InputHTMLAttributes,
  type LabelHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
} from "react";
import { cn } from "@/lib/utils";

/* ---------------------------------------------------------------- Page structure */

/** Page title block. Left-aligned, no eyebrow: the rail already says where you are. */
export function PageHeader({
  title,
  description,
  actions,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="mb-8 flex flex-col gap-4 border-b border-rule pb-6 md:flex-row md:items-end md:justify-between">
      <div className="max-w-[46rem]">
        <h1 className="text-[2rem] font-[650] sm:text-[2.45rem]">{title}</h1>
        {description ? <p className="mt-2 text-[17px] text-ink-2">{description}</p> : null}
        {children}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </header>
  );
}

/** A titled region of a page. Structure comes from the heading and spacing, not a box. */
export function Section({
  title,
  description,
  actions,
  children,
  className,
  ...props
}: Omit<HTMLAttributes<HTMLElement>, "title"> & { title?: ReactNode; description?: ReactNode; actions?: ReactNode }) {
  return (
    <section className={cn("space-y-4", className)} {...props}>
      {title || actions ? (
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="max-w-[44rem]">
            {title ? <h2 className="text-[1.375rem] font-[650]">{title}</h2> : null}
            {description ? <p className="mt-1 text-[15px] text-muted">{description}</p> : null}
          </div>
          {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

/* ---------------------------------------------------------------- Sheet: a document surface */

export function Sheet({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("rounded-sheet border border-rule bg-sheet", className)} {...props} />;
}

export function SheetHead({
  title,
  description,
  actions,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-start justify-between gap-3 border-b border-rule px-5 py-4", className)}>
      <div className="min-w-0 max-w-[42rem]">
        <h3 className="text-[1.125rem] font-[650]">{title}</h3>
        {description ? <p className="mt-0.5 text-sm text-muted">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function SheetBody({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("p-5", className)} {...props} />;
}

/* ---------------------------------------------------------------- Tag */

export const tagVariants = cva(
  "inline-flex items-center gap-1 rounded-tag px-1.5 py-[3px] text-[13px] font-semibold leading-none whitespace-nowrap [&_svg]:size-3.5",
  {
    variants: {
      tone: {
        neutral: "bg-ink/[0.07] text-ink-2",
        outline: "border border-rule-strong text-ink-2",
        ink: "bg-ink text-on-ink",
        good: "bg-down-wash text-down",
        warn: "bg-warn-wash text-warn",
        bad: "bg-up-wash text-up",
        info: "bg-info-wash text-info",
        mark: "bg-mark text-mark-ink",
      },
    },
    defaultVariants: { tone: "neutral" },
  },
);

export type TagTone = NonNullable<VariantProps<typeof tagVariants>["tone"]>;

export function Tag({ className, tone, ...props }: HTMLAttributes<HTMLSpanElement> & VariantProps<typeof tagVariants>) {
  return <span className={cn(tagVariants({ tone }), className)} {...props} />;
}

/* ---------------------------------------------------------------- Form controls */

const control =
  "w-full rounded-control border border-rule-strong/70 bg-control text-[15px] text-ink placeholder:text-muted/80 hover:border-rule-strong focus-visible:border-ink focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-ink disabled:opacity-50 aria-[invalid=true]:border-up";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(({ className, ...props }, ref) => (
  <input ref={ref} className={cn(control, "h-10 px-3", className)} {...props} />
));
Input.displayName = "Input";

export function Label({ className, ...props }: LabelHTMLAttributes<HTMLLabelElement>) {
  return <label className={cn("text-sm font-semibold text-ink-2", className)} {...props} />;
}

export function NativeSelect({ className, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn(control, "h-10 px-3", className)} {...props} />;
}

/** Label + control + hint or error, stacked. */
export function Field({
  label,
  htmlFor,
  hint,
  error,
  errorId,
  children,
  className,
}: {
  label: ReactNode;
  htmlFor?: string;
  hint?: ReactNode;
  error?: ReactNode;
  errorId?: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <Label htmlFor={htmlFor} className="flex items-center gap-1">
        {label}
      </Label>
      {children}
      {error ? (
        <p id={errorId} className="text-[13px] font-semibold text-up">
          {error}
        </p>
      ) : hint ? (
        <p className="text-[13px] text-muted">{hint}</p>
      ) : null}
    </div>
  );
}

/** A yes/no row: the label on the left, the switch on the right, the whole row is the hit target. */
export function ToggleRow({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <label className={cn("flex min-h-11 cursor-pointer items-center justify-between gap-3 border-b border-rule py-2 text-[15px]", className)}>
      {children}
    </label>
  );
}

/* ---------------------------------------------------------------- Feedback */

export function Skeleton({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("animate-pulse rounded-control bg-ink/[0.07]", className)} {...props} />;
}

const NOTE_TONE = {
  neutral: { bar: "border-rule-strong", text: "text-ink" },
  warn: { bar: "border-warn", text: "text-warn" },
  bad: { bar: "border-up", text: "text-up" },
  good: { bar: "border-down", text: "text-down" },
  info: { bar: "border-info", text: "text-info" },
} as const;

/** A margin note: a coloured rule on the left, no tinted box. */
export function Note({
  tone = "neutral",
  title,
  children,
  icon,
  className,
}: {
  tone?: keyof typeof NOTE_TONE;
  title?: ReactNode;
  children?: ReactNode;
  icon?: ReactNode;
  className?: string;
}) {
  const t = NOTE_TONE[tone];
  return (
    <div role="status" className={cn("flex gap-3 border-l-[3px] py-1 pl-3 text-[15px]", t.bar, className)}>
      {icon ? <div className={cn("mt-[3px] shrink-0 [&_svg]:size-4", t.text)}>{icon}</div> : null}
      <div className="min-w-0">
        {title ? <p className={cn("font-semibold", t.text)}>{title}</p> : null}
        {children ? <div className="text-ink-2">{children}</div> : null}
      </div>
    </div>
  );
}

const FIGURE_TONE = { good: "text-down", warn: "text-warn", bad: "text-up", info: "text-info" } as const;

/** A labelled figure. Label above in plain text, value in the figures face. */
export function Figure({
  label,
  value,
  hint,
  tone,
  size = "md",
  className,
  testId,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  tone?: keyof typeof FIGURE_TONE;
  size?: "sm" | "md" | "lg";
  className?: string;
  testId?: string;
}) {
  return (
    <div className={cn("min-w-0", className)} data-testid={testId}>
      <p className="text-sm text-muted">{label}</p>
      <p
        className={cn(
          "fig mt-0.5 font-[620] leading-tight",
          size === "lg" ? "text-[2rem]" : size === "sm" ? "text-lg" : "text-[1.5rem]",
          tone ? FIGURE_TONE[tone] : "text-ink",
        )}
      >
        {value}
      </p>
      {hint ? <p className="mt-0.5 text-[13px] text-muted">{hint}</p> : null}
    </div>
  );
}

/** A row of figures that wraps into as many columns as fit. */
export function FigureRow({ children, className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "grid gap-x-6 gap-y-5 [grid-template-columns:repeat(auto-fit,minmax(min(100%,11rem),1fr))]",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}
