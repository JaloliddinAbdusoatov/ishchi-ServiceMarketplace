import { cn } from "@/lib/utils";

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("loading-sheen rounded-lg bg-muted", className)} />;
}
