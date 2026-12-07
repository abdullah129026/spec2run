import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

// Living Design Copy, buttons page: every variant and state defined.
// Primary lifts 1px on hover, focus is a 2px accent ring offset 2px,
// pressed scales to 0.98, loading swaps the icon for a spinner and never
// changes the button width. No asChild: links use buttonVariants() classes
// directly (Radix Slot breaks on Next Link children).
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-medium transition-all duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-canvas disabled:pointer-events-none disabled:opacity-50 active:scale-[0.98]",
  {
    variants: {
      variant: {
        primary:
          "bg-accent text-on-accent shadow-sm hover:bg-accent-deep hover:-translate-y-px hover:shadow-md",
        secondary:
          "bg-surface text-ink border border-line-2 hover:border-ink hover:shadow-sm",
        ghost: "text-ink hover:bg-elevated",
        destructive:
          "bg-danger text-on-accent shadow-sm hover:opacity-90 hover:-translate-y-px hover:shadow-md",
        outline:
          "border border-line-2 bg-transparent text-ink hover:bg-elevated",
        link: "text-accent-deep underline-offset-4 hover:underline",
      },
      size: {
        sm: "h-8 px-3 text-xs",
        md: "h-9 px-3.5",
        lg: "h-10 px-4",
        icon: "h-9 w-9",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "md",
    },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  loading?: boolean;
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  (
    { className, variant, size, loading = false, children, disabled, ...props },
    ref,
  ) => {
    return (
      <button
        className={cn(buttonVariants({ variant, size, className }))}
        ref={ref}
        disabled={disabled || loading}
        aria-busy={loading || undefined}
        {...props}
      >
        {loading && <Loader2 className="h-4 w-4 animate-spin" aria-hidden />}
        {children}
      </button>
    );
  },
);
Button.displayName = "Button";

export { Button, buttonVariants };
