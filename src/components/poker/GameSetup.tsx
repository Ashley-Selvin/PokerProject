import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Card } from '@/components/ui/card';
import { cn } from '@/lib/utils';

interface GameSetupProps {
  onStartGame: (gameMode: 'ai' | 'multiplayer', playerNames: string[]) => void;
}

export function GameSetup({ onStartGame }: GameSetupProps) {
  const [gameMode, setGameMode] = useState<'ai' | 'multiplayer'>('ai');
  const [playerCount, setPlayerCount] = useState(2);
  const [playerNames, setPlayerNames] = useState(['You', 'AI Player 1']);

  const updatePlayerNames = (count: number) => {
    const names = ['You'];
    
    if (gameMode === 'ai') {
      for (let i = 1; i < count; i++) {
        names.push(`AI Player ${i}`);
      }
    } else {
      for (let i = 1; i < count; i++) {
        names.push(`Player ${i + 1}`);
      }
    }
    
    setPlayerNames(names);
  };

  const handlePlayerCountChange = (count: number) => {
    setPlayerCount(count);
    updatePlayerNames(count);
  };

  const handleGameModeChange = (mode: 'ai' | 'multiplayer') => {
    setGameMode(mode);
    updatePlayerNames(playerCount);
  };

  const handleNameChange = (index: number, name: string) => {
    const newNames = [...playerNames];
    newNames[index] = name;
    setPlayerNames(newNames);
  };

  const handleStartGame = () => {
    onStartGame(gameMode, playerNames);
  };

  return (
    <div className="min-h-screen bg-gradient-dark flex items-center justify-center p-4">
      <Card className="w-full max-w-md p-8 bg-background/95 backdrop-blur-sm border-gold/30">
        <div className="text-center mb-8">
          <h1 className="text-4xl font-bold bg-gradient-gold bg-clip-text text-transparent mb-2">
            Texas Hold'em
          </h1>
          <p className="text-muted-foreground">Configure your poker game</p>
        </div>

        {/* Game Mode Selection */}
        <div className="space-y-4 mb-6">
          <h3 className="font-semibold text-foreground">Game Mode</h3>
          <div className="grid grid-cols-2 gap-2">
            <Button
              variant={gameMode === 'ai' ? 'poker' : 'outline'}
              onClick={() => handleGameModeChange('ai')}
              className="h-12"
            >
              🤖 vs AI
            </Button>
            <Button
              variant={gameMode === 'multiplayer' ? 'poker' : 'outline'}
              onClick={() => handleGameModeChange('multiplayer')}
              className="h-12"
            >
              👥 Multiplayer
            </Button>
          </div>
        </div>

        {/* Player Count */}
        <div className="space-y-4 mb-6">
          <h3 className="font-semibold text-foreground">Number of Players</h3>
          <div className="grid grid-cols-4 gap-2">
            {[2, 3, 4, 5].map(count => (
              <Button
                key={count}
                variant={playerCount === count ? 'poker' : 'outline'}
                onClick={() => handlePlayerCountChange(count)}
                size="sm"
              >
                {count}
              </Button>
            ))}
          </div>
        </div>

        {/* Player Names */}
        <div className="space-y-4 mb-6">
          <h3 className="font-semibold text-foreground">Player Names</h3>
          <div className="space-y-2">
            {playerNames.map((name, index) => (
              <Input
                key={index}
                value={name}
                onChange={(e) => handleNameChange(index, e.target.value)}
                placeholder={`Player ${index + 1}`}
                disabled={index > 0 && gameMode === 'ai'}
                className={cn(
                  "text-foreground placeholder:text-muted-foreground",
                  index === 0 && "border-accent bg-accent/5",
                  index > 0 && gameMode === 'ai' && "opacity-60"
                )}
              />
            ))}
          </div>
        </div>

        {/* Game Rules Info */}
        <div className="bg-muted/20 rounded-lg p-4 mb-6 text-sm text-muted-foreground">
          <h4 className="font-semibold text-foreground mb-2">Game Rules:</h4>
          <ul className="space-y-1">
            <li>• Starting chips: $1,000</li>
            <li>• Small blind: $10, Big blind: $20</li>
            <li>• Texas Hold'em rules</li>
            <li>• Best 5-card hand wins</li>
          </ul>
        </div>

        {/* Start Game Button */}
        <Button
          onClick={handleStartGame}
          variant="poker"
          size="lg"
          className="w-full h-12 text-lg"
          disabled={playerNames.some(name => name.trim() === '')}
        >
          🎰 Start Game
        </Button>
      </Card>
    </div>
  );
}