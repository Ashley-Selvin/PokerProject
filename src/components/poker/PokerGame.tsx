import { useState, useEffect } from 'react';
import { GameState, Player, Card } from '@/types/poker';
import { createDeck, dealCard, evaluateHand, determineWinner, getAIAction } from '@/utils/poker';
import { PlayerSeat } from './PlayerSeat';
import { PokerTable } from './PokerTable';
import { ActionPanel } from './ActionPanel';
import { Button } from '@/components/ui/button';
import { useToast } from '@/hooks/use-toast';

interface PokerGameProps {
  gameMode: 'ai' | 'multiplayer';
  playerNames: string[];
}

export function PokerGame({ gameMode, playerNames }: PokerGameProps) {
  const { toast } = useToast();
  const [gameState, setGameState] = useState<GameState | null>(null);
  const [isDealing, setIsDealing] = useState(false);

  // Continue with current players
  const continueGame = () => {
    if (!gameState) return;
    
    const deck = createDeck();
    let currentDeck = deck;
    
    // Reset players for new round, keep current chips
    const updatedPlayers = gameState.players.map((player, index) => ({
      ...player,
      holeCards: [],
      currentBet: 0,
      hasActed: false,
      isFolded: false,
      isAllIn: false,
      isDealer: (gameState.dealerIndex + 1) % gameState.players.length === index,
      isActive: false
    }));

    // Deal new hole cards
    updatedPlayers.forEach(player => {
      for (let i = 0; i < 2; i++) {
        const { card, remainingDeck } = dealCard(currentDeck);
        player.holeCards.push(card);
        currentDeck = remainingDeck;
      }
    });

    // Move dealer and set blinds
    const newDealerIndex = (gameState.dealerIndex + 1) % updatedPlayers.length;
    const smallBlindIndex = (newDealerIndex + 1) % updatedPlayers.length;
    const bigBlindIndex = (newDealerIndex + 2) % updatedPlayers.length;
    
    const smallBlind = gameState.smallBlind;
    const bigBlind = gameState.bigBlind;
    
    updatedPlayers[smallBlindIndex].currentBet = smallBlind;
    updatedPlayers[smallBlindIndex].chips -= smallBlind;
    updatedPlayers[bigBlindIndex].currentBet = bigBlind;
    updatedPlayers[bigBlindIndex].chips -= bigBlind;

    const newGameState: GameState = {
      ...gameState,
      players: updatedPlayers,
      communityCards: [],
      deck: currentDeck,
      pot: smallBlind + bigBlind,
      currentBet: bigBlind,
      activePlayerIndex: (newDealerIndex + 3) % updatedPlayers.length,
      dealerIndex: newDealerIndex,
      phase: 'preflop',
      winners: [],
      isGameComplete: false
    };

    setGameState(newGameState);
  };

  // Initialize game
  const initializeGame = () => {
    const deck = createDeck();
    let currentDeck = deck;
    
    // Create players
    const players: Player[] = playerNames.map((name, index) => ({
      id: `player-${index}`,
      name,
      chips: 1000,
      holeCards: [],
      currentBet: 0,
      hasActed: false,
      isFolded: false,
      isAllIn: false,
      isDealer: index === 0,
      isActive: index === 1, // First player after dealer starts
      position: index
    }));

    // Deal hole cards
    players.forEach(player => {
      for (let i = 0; i < 2; i++) {
        const { card, remainingDeck } = dealCard(currentDeck);
        player.holeCards.push(card);
        currentDeck = remainingDeck;
      }
    });

    // Set blinds
    const smallBlind = 10;
    const bigBlind = 20;
    players[1].currentBet = smallBlind;
    players[1].chips -= smallBlind;
    if (players[2]) {
      players[2].currentBet = bigBlind;
      players[2].chips -= bigBlind;
    } else {
      players[0].currentBet = bigBlind;
      players[0].chips -= bigBlind;
    }

    const newGameState: GameState = {
      players,
      communityCards: [],
      deck: currentDeck,
      pot: smallBlind + bigBlind,
      currentBet: bigBlind,
      activePlayerIndex: players.length > 2 ? 0 : 1,
      dealerIndex: 0,
      phase: 'preflop',
      winners: [],
      isGameComplete: false,
      smallBlind,
      bigBlind
    };

    setGameState(newGameState);
  };

  // Handle player action
  const handlePlayerAction = (action: string, amount?: number) => {
    if (!gameState || isDealing) return;

    const newGameState = { ...gameState };
    const currentPlayer = newGameState.players[newGameState.activePlayerIndex];

    switch (action) {
      case 'fold':
        currentPlayer.isFolded = true;
        currentPlayer.hasActed = true;
        break;
      
      case 'check':
        currentPlayer.hasActed = true;
        break;
      
      case 'call':
        const callAmount = newGameState.currentBet - currentPlayer.currentBet;
        currentPlayer.currentBet = newGameState.currentBet;
        currentPlayer.chips -= callAmount;
        newGameState.pot += callAmount;
        currentPlayer.hasActed = true;
        break;
      
      case 'raise':
        if (amount) {
          const raiseAmount = amount - currentPlayer.currentBet;
          currentPlayer.chips -= raiseAmount;
          currentPlayer.currentBet = amount;
          newGameState.currentBet = amount;
          newGameState.pot += raiseAmount;
          currentPlayer.hasActed = true;
          
          // Reset other players' hasActed status
          newGameState.players.forEach(p => {
            if (p.id !== currentPlayer.id && !p.isFolded) {
              p.hasActed = false;
            }
          });
        }
        break;
    }

    // Move to next player
    moveToNextPlayer(newGameState);
    setGameState(newGameState);
  };

  // Move to next active player
  const moveToNextPlayer = (gameState: GameState) => {
    const activePlayers = gameState.players.filter(p => !p.isFolded);
    
    if (activePlayers.length === 1) {
      // Only one player left, they win
      gameState.winners = activePlayers;
      gameState.isGameComplete = true;
      return;
    }

    // Check if betting round is complete
    const playersWhoNeedToAct = activePlayers.filter(p => 
      !p.hasActed || (p.currentBet < gameState.currentBet && !p.isAllIn)
    );

    if (playersWhoNeedToAct.length === 0) {
      // Move to next phase
      nextPhase(gameState);
      return;
    }

    // Find next active player
    let nextPlayerIndex = (gameState.activePlayerIndex + 1) % gameState.players.length;
    while (gameState.players[nextPlayerIndex].isFolded) {
      nextPlayerIndex = (nextPlayerIndex + 1) % gameState.players.length;
    }
    
    gameState.activePlayerIndex = nextPlayerIndex;
  };

  // Move to next phase
  const nextPhase = (gameState: GameState) => {
    setIsDealing(true);
    
    setTimeout(() => {
      let currentDeck = gameState.deck;

      switch (gameState.phase) {
        case 'preflop':
          // Deal flop (3 cards)
          for (let i = 0; i < 3; i++) {
            const { card, remainingDeck } = dealCard(currentDeck);
            gameState.communityCards.push(card);
            currentDeck = remainingDeck;
          }
          gameState.phase = 'flop';
          break;
        
        case 'flop':
          // Deal turn (1 card)
          const { card: turnCard, remainingDeck: turnDeck } = dealCard(currentDeck);
          gameState.communityCards.push(turnCard);
          currentDeck = turnDeck;
          gameState.phase = 'turn';
          break;
        
        case 'turn':
          // Deal river (1 card)
          const { card: riverCard, remainingDeck: riverDeck } = dealCard(currentDeck);
          gameState.communityCards.push(riverCard);
          currentDeck = riverDeck;
          gameState.phase = 'river';
          break;
        
        case 'river':
          // Showdown
          gameState.phase = 'showdown';
          gameState.winners = determineWinner(gameState.players, gameState.communityCards);
          gameState.isGameComplete = true;
          
          // Distribute pot
          const winnerShare = Math.floor(gameState.pot / gameState.winners.length);
          gameState.winners.forEach(winner => {
            winner.chips += winnerShare;
          });
          
          setIsDealing(false);
          return;
      }

      gameState.deck = currentDeck;
      
      // Reset for new betting round
      gameState.players.forEach(p => {
        p.hasActed = false;
        p.currentBet = 0;
      });
      gameState.currentBet = 0;
      gameState.activePlayerIndex = (gameState.dealerIndex + 1) % gameState.players.length;
      
      setIsDealing(false);
    }, 1000);
  };

  // AI player logic
  useEffect(() => {
    if (!gameState || isDealing || gameState.isGameComplete) return;
    
    const currentPlayer = gameState.players[gameState.activePlayerIndex];
    
    if (gameMode === 'ai' && currentPlayer.name.includes('AI')) {
      const timer = setTimeout(() => {
        const aiDecision = getAIAction(currentPlayer, gameState);
        handlePlayerAction(aiDecision.action, aiDecision.amount);
      }, 1500);
      
      return () => clearTimeout(timer);
    }
  }, [gameState?.activePlayerIndex, gameState?.phase]);

  // Initialize game on mount
  useEffect(() => {
    initializeGame();
  }, []);

  if (!gameState) {
    return (
      <div className="min-h-screen bg-gradient-dark flex items-center justify-center">
        <div className="text-center">
          <h2 className="text-2xl font-bold text-foreground mb-4">Setting up the game...</h2>
          <Button onClick={initializeGame} variant="poker">
            Start Game
          </Button>
        </div>
      </div>
    );
  }

  const currentPlayer = gameState.players[gameState.activePlayerIndex];
  const humanPlayer = gameState.players.find(p => !p.name.includes('AI'));
  const isHumanTurn = currentPlayer && !currentPlayer.name.includes('AI');

  return (
    <div className="min-h-screen bg-gradient-dark p-4">
      {/* Header */}
      <div className="text-center mb-6">
        <h1 className="text-4xl font-bold bg-gradient-gold bg-clip-text text-transparent mb-2">
          Texas Hold'em Poker
        </h1>
        <div className="text-gold text-lg">
          {gameState.phase.charAt(0).toUpperCase() + gameState.phase.slice(1)} Phase
        </div>
      </div>

      {/* Game Table */}
      <div className="max-w-6xl mx-auto">
        <PokerTable
          communityCards={gameState.communityCards}
          pot={gameState.pot}
          phase={gameState.phase}
          className="mb-8"
        />

        {/* Players */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 mb-6">
          {gameState.players.map((player, index) => (
            <PlayerSeat
              key={player.id}
              player={player}
              isActive={index === gameState.activePlayerIndex}
              showCards={gameState.phase === 'showdown' || player.name === humanPlayer?.name}
            />
          ))}
        </div>

        {/* Action Panel */}
        {isHumanTurn && !gameState.isGameComplete && (
          <div className="max-w-md mx-auto">
            <ActionPanel
              currentBet={gameState.currentBet}
              playerChips={currentPlayer.chips}
              playerCurrentBet={currentPlayer.currentBet}
              canCheck={gameState.currentBet === currentPlayer.currentBet}
              canCall={gameState.currentBet > currentPlayer.currentBet && currentPlayer.chips >= (gameState.currentBet - currentPlayer.currentBet)}
              canRaise={currentPlayer.chips > (gameState.currentBet - currentPlayer.currentBet)}
              onAction={handlePlayerAction}
              disabled={isDealing}
            />
          </div>
        )}

        {/* Game Over */}
        {gameState.isGameComplete && (
          <div className="text-center bg-background/90 backdrop-blur-sm rounded-xl p-6 max-w-md mx-auto">
            <h2 className="text-2xl font-bold text-foreground mb-4">Round Complete!</h2>
            <div className="space-y-2 mb-6">
              {gameState.winners.map(winner => (
                <div key={winner.id} className="text-accent font-bold">
                  🏆 {winner.name} wins ${Math.floor(gameState.pot / gameState.winners.length)}!
                </div>
              ))}
            </div>
            <div className="space-y-3">
              <Button onClick={continueGame} variant="poker" size="lg" className="w-full">
                Continue Playing
              </Button>
              <Button onClick={initializeGame} variant="outline" size="lg" className="w-full">
                New Game
              </Button>
            </div>
          </div>
        )}

        {/* Current Turn Indicator */}
        {!gameState.isGameComplete && !isDealing && (
          <div className="text-center mt-4">
            <div className="text-accent font-bold">
              {currentPlayer.name}'s Turn
            </div>
          </div>
        )}
      </div>
    </div>
  );
}