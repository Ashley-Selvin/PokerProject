import { useState } from 'react';
import { GameSetup } from '@/components/poker/GameSetup';
import { PokerGame } from '@/components/poker/PokerGame';

const Index = () => {
  const [gameStarted, setGameStarted] = useState(false);
  const [gameMode, setGameMode] = useState<'ai' | 'multiplayer'>('ai');
  const [playerNames, setPlayerNames] = useState<string[]>([]);

  const handleStartGame = (mode: 'ai' | 'multiplayer', names: string[]) => {
    setGameMode(mode);
    setPlayerNames(names);
    setGameStarted(true);
  };

  const handleBackToSetup = () => {
    setGameStarted(false);
  };

  if (gameStarted) {
    return (
      <PokerGame 
        gameMode={gameMode} 
        playerNames={playerNames}
      />
    );
  }

  return (
    <GameSetup onStartGame={handleStartGame} />
  );
};

export default Index;
