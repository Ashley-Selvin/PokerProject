import { Player } from '@/types/poker';
import { Card } from './Card';
import { PokerChip } from './PokerChip';
import { cn } from '@/lib/utils';

interface PlayerSeatProps {
  player: Player;
  isActive: boolean;
  showCards?: boolean;
  className?: string;
}

export function PlayerSeat({ player, isActive, showCards = false, className }: PlayerSeatProps) {
  const getChipStacks = (chips: number) => {
    const stacks = [];
    let remaining = chips;
    
    const denominations = [1000, 500, 100, 25, 10, 5, 1];
    
    denominations.forEach(denom => {
      const count = Math.floor(remaining / denom);
      if (count > 0) {
        stacks.push({ value: denom, count });
        remaining -= count * denom;
      }
    });
    
    return stacks;
  };

  return (
    <div className={cn(
      "relative p-4 rounded-xl transition-all duration-300",
      "bg-gradient-to-br from-muted/20 to-muted/10 border border-border",
      isActive && "ring-2 ring-accent animate-pulse-gold",
      player.isFolded && "opacity-50 grayscale",
      className
    )}>
      {/* Player Info */}
      <div className="flex items-center gap-2 mb-2">
        <div className={cn(
          "w-3 h-3 rounded-full",
          player.isDealer ? "bg-accent animate-pulse" : "bg-muted"
        )} />
        <span className="font-semibold text-foreground">{player.name}</span>
        {player.isDealer && (
          <span className="text-xs bg-accent text-accent-foreground px-2 py-1 rounded-full">
            DEALER
          </span>
        )}
      </div>

      {/* Hole Cards */}
      <div className="flex gap-1 mb-3">
        {player.holeCards.map((card, index) => (
          <Card
            key={card.id}
            card={card}
            faceDown={!showCards && !player.isFolded}
            className="scale-75"
            isAnimating={false}
          />
        ))}
      </div>

      {/* Chip Stacks */}
      <div className="flex flex-wrap gap-1 mb-2">
        {getChipStacks(player.chips).map((stack, index) => (
          <PokerChip
            key={`${stack.value}-${index}`}
            value={stack.value}
            count={Math.min(stack.count, 10)}
            size="sm"
          />
        ))}
      </div>

      {/* Current Bet */}
      {player.currentBet > 0 && (
        <div className="bg-accent/20 rounded-lg p-2 text-center">
          <div className="text-xs text-muted-foreground">Current Bet</div>
          <div className="font-bold text-accent">${player.currentBet}</div>
        </div>
      )}

      {/* Player Status */}
      {player.isFolded && (
        <div className="absolute inset-0 bg-destructive/20 rounded-xl flex items-center justify-center">
          <span className="bg-destructive text-destructive-foreground px-3 py-1 rounded-full font-bold">
            FOLDED
          </span>
        </div>
      )}

      {player.isAllIn && (
        <div className="absolute -top-2 -right-2 bg-accent text-accent-foreground px-2 py-1 rounded-full text-xs font-bold">
          ALL IN
        </div>
      )}
    </div>
  );
}