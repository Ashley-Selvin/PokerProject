import { Card as CardType } from '@/types/poker';
import { cn } from '@/lib/utils';

interface CardProps {
  card: CardType;
  faceDown?: boolean;
  className?: string;
  isAnimating?: boolean;
}

const suitSymbols = {
  hearts: '♥',
  diamonds: '♦',
  clubs: '♣',
  spades: '♠'
};

const suitColors = {
  hearts: 'text-red-500',
  diamonds: 'text-red-500',
  clubs: 'text-gray-800',
  spades: 'text-gray-800'
};

export function Card({ card, faceDown = false, className, isAnimating = false }: CardProps) {
  if (faceDown) {
    return (
      <div className={cn(
        "w-16 h-24 bg-gradient-to-br from-blue-800 to-blue-900 border-2 border-blue-700",
        "rounded-lg shadow-card flex items-center justify-center",
        "bg-[radial-gradient(circle_at_center,_var(--tw-gradient-stops))]",
        isAnimating && "animate-deal-card",
        className
      )}>
        <div className="text-blue-300 text-xs font-bold">POKER</div>
      </div>
    );
  }

  return (
    <div className={cn(
      "w-16 h-24 bg-card border-2 border-gray-300 rounded-lg shadow-card",
      "flex flex-col justify-between p-1 transition-all duration-300",
      "hover:shadow-lg hover:-translate-y-1",
      isAnimating && "animate-deal-card",
      className
    )}>
      <div className="flex flex-col items-start">
        <div className={cn("text-sm font-bold", suitColors[card.suit])}>
          {card.rank}
        </div>
        <div className={cn("text-lg leading-none", suitColors[card.suit])}>
          {suitSymbols[card.suit]}
        </div>
      </div>
      
      <div className="flex flex-col items-end rotate-180">
        <div className={cn("text-sm font-bold", suitColors[card.suit])}>
          {card.rank}
        </div>
        <div className={cn("text-lg leading-none", suitColors[card.suit])}>
          {suitSymbols[card.suit]}
        </div>
      </div>
    </div>
  );
}