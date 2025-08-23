import { cn } from '@/lib/utils';

interface PokerChipProps {
  value: number;
  count?: number;
  className?: string;
  size?: 'sm' | 'md' | 'lg';
}

const chipColors: Record<number, string> = {
  1: 'bg-chip-white border-gray-400 text-gray-800',
  5: 'bg-chip-red border-red-600 text-white',
  10: 'bg-chip-blue border-blue-600 text-white',
  25: 'bg-chip-green border-green-600 text-white',
  100: 'bg-chip-black border-gray-600 text-white',
  500: 'bg-purple-600 border-purple-700 text-white',
  1000: 'bg-gold border-gold-dark text-gray-900'
};

const chipSizes = {
  sm: 'w-8 h-8 text-xs',
  md: 'w-12 h-12 text-sm',
  lg: 'w-16 h-16 text-base'
};

export function PokerChip({ value, count = 1, className, size = 'md' }: PokerChipProps) {
  const chipColor = chipColors[value] || chipColors[1];
  
  return (
    <div className="relative inline-block">
      {Array.from({ length: Math.min(count, 5) }).map((_, index) => (
        <div
          key={index}
          className={cn(
            "absolute rounded-full border-4 flex items-center justify-center font-bold",
            "shadow-chip animate-chip-stack",
            chipColor,
            chipSizes[size],
            className
          )}
          style={{
            top: `${-index * 2}px`,
            left: `${index * 1}px`,
            zIndex: count - index,
            animationDelay: `${index * 0.1}s`
          }}
        >
          {value}
        </div>
      ))}
      {count > 5 && (
        <div className={cn(
          "absolute -top-2 -right-1 bg-accent text-accent-foreground",
          "rounded-full w-5 h-5 flex items-center justify-center text-xs font-bold",
          "z-10"
        )}>
          {count}
        </div>
      )}
    </div>
  );
}