import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

// Badges name state in one or two words. They are never buttons and never
// the only place a state is explained.
const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium",
  {
    variants: {
      variant: {
        default: "border-transparent bg-accent-tint text-accent-deep",
        secondary: "border-line bg-elevated text-ink-dim",
        destructive: "border-transparent bg-danger/10 text-danger",
        warning: "border-transparent bg-warn/10 text-warn",
        outline: "border-line-2 bg-transparent text-ink-dim",
        success: "border-transparent bg-ok/10 text-ok",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, ...props }: BadgeProps) {
  return (
    <span className={cn(badgeVariants({ variant }), className)} {...props} />
  );
}

export { Badge, badgeVariants };
