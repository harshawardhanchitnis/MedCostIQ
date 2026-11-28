import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const buttonVariants = cva(
  "inline-flex select-none items-center justify-center gap-2 whitespace-nowrap rounded-control font-semibold transition-[background-color,border-color,color,box-shadow] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink disabled:pointer-events-none disabled:opacity-45 [&_svg]:size-[1.05em] [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        /** Ink-filled: the one action a panel exists for. */
        default: "bg-ink text-on-ink hover:bg-ink-2 active:translate-y-px",
        /** Outlined ink: secondary actions that still matter. */
        outline: "border border-ink/80 bg-transparent text-ink hover:bg-ink/[0.06]",
        secondary: "border border-rule bg-control text-ink hover:border-rule-strong",
        ghost: "text-ink-2 hover:bg-ink/[0.06] hover:text-ink",
        link: "h-auto px-0 text-ink underline decoration-rule-strong underline-offset-4 hover:decoration-ink",
        danger: "bg-up text-white hover:bg-up/90 dark:text-paper",
      },
      size: {
        default: "h-10 px-4 text-[15px]",
        sm: "h-8 px-3 text-[13px]",
        lg: "h-12 px-5 text-base",
        icon: "size-9",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, type, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";
    return (
      <Comp
        ref={ref}
        type={asChild ? undefined : (type ?? "button")}
        className={cn(buttonVariants({ variant, size }), className)}
        {...props}
      />
    );
  },
);
Button.displayName = "Button";
