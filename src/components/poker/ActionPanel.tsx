import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useState } from 'react';
import { cn } from '@/lib/utils';

/**
 * Props for the ActionPanel component
 * 
 * @property currentBet        - The current highest bet on the table
 * @property playerChips       - The total number of chips the player has
 * @property playerCurrentBet  - The amount the player has already contributed to the pot
 * @property canCheck          - Whether the player is allowed to check
 * @property canCall           - Whether the player is allowed to call
 * @property canRaise          - Whether the player is allowed to raise
 * @property onAction          - Callback fired when the player performs an action ("fold", "check", "call", "raise")
 * @property disabled          - If true, disables all interactions with the panel
 */
interface ActionPanelProps {
  currentBet: number;
  playerChips: number;
  playerCurrentBet: number;
  canCheck: boolean;
  canCall: boolean;
  canRaise: boolean;
  onAction: (action: string, amount?: number) => void;
  disabled?: boolean;
}

/**
 * ActionPanel Component
 * 
 * Represents the player's available actions during their turn in a poker-style game.
 * Provides buttons for folding, checking, calling, or raising, as well as chip and bet info.
 */
export function ActionPanel({
  currentBet,
  playerChips,
  playerCurrentBet,
  canCheck,
  canCall,
  canRaise,
  onAction,
  disabled = false,
}: ActionPanelProps) {
  
  // State for the raise amount, initialized to double the current bet
  const [raiseAmount, setRaiseAmount] = useState(currentBet * 2);

  // Derived values for betting logic
  const callAmount = currentBet - playerCurrentBet; // How much player needs to call
  const minRaise = currentBet * 2;                  // Minimum raise (commonly 2x current bet)
  const maxRaise = playerChips;                     // Max raise = all in

  // Handle when the player clicks the "Raise" button
  const handleRaise = () => {
    if (raiseAmount >= minRaise && raiseAmount <= maxRaise) {
      onAction('raise', raiseAmount);
    }
  };

  return (
    <div
      className={cn(
        "bg-background/95 backdrop-blur-sm border border-border rounded-xl p-6",
        "shadow-elegant",
        disabled && "opacity-50 pointer-events-none" // Gray out if disabled
      )}
    >
      {/* Title */}
      <h3 className="text-lg font-bold text-foreground mb-4 text-center">
        Your Turn
      </h3>
      
      {/* Fold + Check/Call Buttons */}
      <div className="grid grid-cols-2 gap-3 mb-4">
        
        {/* Fold Button */}
        <Button
          variant="fold"
          onClick={() => onAction('fold')}
          className="h-12"
        >
          Fold
        </Button>

        {/* Check (if allowed) or Call (if required) */}
        {canCheck ? (
          <Button
            variant="call"
            onClick={() => onAction('check')}
            className="h-12"
          >
            Check
          </Button>
        ) : canCall ? (
          <Button
            variant="call"
            onClick={() => onAction('call')}
            className="h-12"
          >
            Call ${callAmount}
          </Button>
        ) : (
          <Button variant="call" disabled className="h-12">
            Cannot Call
          </Button>
        )}
      </div>

      {/* Raise Section (only if player is allowed to raise) */}
      {canRaise && (
        <div className="space-y-3">
          
          {/* Raise input + button */}
          <div className="flex items-center gap-2">
            <Input
              type="number"
              value={raiseAmount}
              onChange={(e) => setRaiseAmount(Number(e.target.value))}
              min={minRaise}
              max={maxRaise}
              className="bg-muted/50"
            />
            <Button
              variant="raise"
              onClick={handleRaise}
              disabled={raiseAmount < minRaise || raiseAmount > maxRaise}
              className="px-6"
            >
              Raise
            </Button>
          </div>
          
          {/* Quick raise shortcuts */}
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setRaiseAmount(minRaise)}
            >
              Min (${minRaise})
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setRaiseAmount(Math.floor(maxRaise / 2))}
            >
              Half Pot
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setRaiseAmount(maxRaise)}
            >
              All In
            </Button>
          </div>
        </div>
      )}

      {/* Player Information (chips + current bet) */}
      <div className="mt-4 pt-4 border-t border-border">
        <div className="flex justify-between text-sm text-muted-foreground">
          <span>Your Chips: ${playerChips.toLocaleString()}</span>
          <span>Current Bet: ${playerCurrentBet}</span>
        </div>
      </div>
    </div>
  );
}
