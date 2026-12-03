// shadcn/ui Button（深色主题，复刻小凡配色）
import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "../../lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#e2b857] disabled:pointer-events-none disabled:opacity-45 cursor-pointer",
  {
    variants: {
      variant: {
        default: "bg-[#e2b857] text-[#141210] font-semibold hover:brightness-110",
        ghost: "text-[#98938a] hover:bg-[#e2b857]/15 hover:text-[#ece8df]",
        outline:
          "border border-[var(--wb-border)] text-[#98938a] hover:text-[#ece8df] hover:border-[#e2b857]",
        secondary: "bg-[#1e1f24] text-[#ece8df] hover:bg-[#242019]",
        danger: "bg-[#e5735f] text-white hover:brightness-110",
      },
      size: {
        default: "h-9 px-4",
        sm: "h-8 px-3 text-xs",
        lg: "h-10 px-6",
        icon: "h-9 w-9",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, ...props }, ref) => (
    <button
      ref={ref}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  ),
);
Button.displayName = "Button";

export { Button, buttonVariants };
