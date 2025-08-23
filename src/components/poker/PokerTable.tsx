import { Card } from './Card';
import { PokerChip } from './PokerChip';
import { cn } from '@/lib/utils';
import { Card as CardType } from '@/types/poker';

interface PokerTableProps {
  communityCards: CardType[];
  pot: number;
  phase: string;
  className?: string;
}

export function PokerTable({ communityCards, pot, phase, className }: PokerTableProps) {
  const getPotChips = (amount: number) => {
    const chips = [];
    let remaining = amount;
    
    const denominations = [1000, 500, 100, 25, 10, 5, 1];
    
    denominations.forEach(denom => {
      const count = Math.floor(remaining / denom);
      if (count > 0) {
        chips.push({ value: denom, count });
        remaining -= count * denom;
      }
    });
    
    return chips;
  };

  return (
    <div className={cn(
      "relative w-full max-w-4xl mx-auto rounded-full",
      "bg-gradient-felt border-8 border-gold/30 shadow-elegant",
      "p-8 aspect-[2/1]",
      className
    )}>
      {/* Table felt pattern */}
      <div className="absolute inset-4 rounded-full opacity-10 bg-[radial-gradient(circle_at_center,_transparent_40%,_hsl(var(--felt-dark))_60%)]" />
      
      {/* Community Cards Area */}
      <div className="absolute top-1/2 left-1/2 transform -translate-x-1/2 -translate-y-1/2">
        <div className="text-center mb-4">
          <h3 className="text-gold font-bold text-lg mb-2">
            {phase.toUpperCase()}
          </h3>
          
          {/* Community Cards */}
          <div className="flex gap-2 justify-center mb-4">
            {communityCards.map((card, index) => (
              <Card
                key={card.id}
                card={card}
                isAnimating={false}
                className="scale-90"
              />
            ))}
            
            {/* Placeholder cards */}
            {Array.from({ length: 5 - communityCards.length }).map((_, index) => (
              <div
                key={`placeholder-${index}`}
                className="w-16 h-24 rounded-lg border-2 border-dashed border-gold/30 scale-90"
              />
            ))}
          </div>
        </div>

        {/* Pot */}
        <div className="text-center">
          <div className="bg-background/80 rounded-lg p-4 border border-gold/50">
            <h4 className="text-gold font-bold text-sm mb-2">POT</h4>
            <div className="text-2xl font-bold text-foreground mb-2">
              ${pot.toLocaleString()}
            </div>
            
            {/* Pot Chips Visualization */}
            <div className="flex flex-wrap gap-1 justify-center">
              {getPotChips(pot).slice(0, 3).map((chip, index) => (
                <PokerChip
                  key={`pot-${chip.value}-${index}`}
                  value={chip.value}
                  count={Math.min(chip.count, 8)}
                  size="sm"
                />
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Decorative elements */}
      <div className="absolute top-4 left-4 w-8 h-8 rounded-full bg-gold/20 animate-pulse" />
      <div className="absolute top-4 right-4 w-6 h-6 rounded-full bg-gold/30 animate-pulse" style={{ animationDelay: '0.5s' }} />
      <div className="absolute bottom-4 left-4 w-4 h-4 rounded-full bg-gold/15 animate-pulse" style={{ animationDelay: '1s' }} />
      <div className="absolute bottom-4 right-4 w-10 h-10 rounded-full bg-gold/10 animate-pulse" style={{ animationDelay: '1.5s' }} />
    </div>
  );
}