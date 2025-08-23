import { Card, Suit, Rank, HandRank, Player } from '@/types/poker';

const suits: Suit[] = ['hearts', 'diamonds', 'clubs', 'spades'];
const ranks: Rank[] = ['A', '2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K'];

export function createDeck(): Card[] {
  const deck: Card[] = [];
  suits.forEach(suit => {
    ranks.forEach(rank => {
      deck.push({
        suit,
        rank,
        id: `${rank}-${suit}`
      });
    });
  });
  return shuffleDeck(deck);
}

export function shuffleDeck(deck: Card[]): Card[] {
  const shuffled = [...deck];
  for (let i = shuffled.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
  }
  return shuffled;
}

export function dealCard(deck: Card[]): { card: Card; remainingDeck: Card[] } {
  const card = deck[0];
  const remainingDeck = deck.slice(1);
  return { card, remainingDeck };
}

function getRankValue(rank: Rank): number {
  if (rank === 'A') return 14;
  if (rank === 'K') return 13;
  if (rank === 'Q') return 12;
  if (rank === 'J') return 11;
  return parseInt(rank);
}

function isFlush(cards: Card[]): boolean {
  const suits = cards.map(card => card.suit);
  return suits.every(suit => suit === suits[0]);
}

function isStraight(cards: Card[]): boolean {
  const values = cards.map(card => getRankValue(card.rank)).sort((a, b) => a - b);
  
  // Check for regular straight
  for (let i = 0; i < values.length - 1; i++) {
    if (values[i + 1] - values[i] !== 1) {
      // Check for ace-low straight (A-2-3-4-5)
      if (values[0] === 2 && values[values.length - 1] === 14) {
        const acelow = [1, ...values.slice(0, -1)];
        for (let j = 0; j < acelow.length - 1; j++) {
          if (acelow[j + 1] - acelow[j] !== 1) return false;
        }
        return true;
      }
      return false;
    }
  }
  return true;
}

function getCardCounts(cards: Card[]): Map<Rank, number> {
  const counts = new Map<Rank, number>();
  cards.forEach(card => {
    counts.set(card.rank, (counts.get(card.rank) || 0) + 1);
  });
  return counts;
}

export function evaluateHand(playerCards: Card[], communityCards: Card[]): HandRank {
  const allCards = [...playerCards, ...communityCards];
  const bestHand = getBestFiveCardHand(allCards);
  
  const isFlushHand = isFlush(bestHand);
  const isStraightHand = isStraight(bestHand);
  const counts = getCardCounts(bestHand);
  const countValues = Array.from(counts.values()).sort((a, b) => b - a);
  
  if (isFlushHand && isStraightHand) {
    const values = bestHand.map(card => getRankValue(card.rank)).sort((a, b) => b - a);
    if (values[0] === 14 && values[1] === 13) {
      return { rank: 10, name: 'Royal Flush', cards: bestHand };
    }
    return { rank: 9, name: 'Straight Flush', cards: bestHand };
  }
  
  if (countValues[0] === 4) {
    return { rank: 8, name: 'Four of a Kind', cards: bestHand };
  }
  
  if (countValues[0] === 3 && countValues[1] === 2) {
    return { rank: 7, name: 'Full House', cards: bestHand };
  }
  
  if (isFlushHand) {
    return { rank: 6, name: 'Flush', cards: bestHand };
  }
  
  if (isStraightHand) {
    return { rank: 5, name: 'Straight', cards: bestHand };
  }
  
  if (countValues[0] === 3) {
    return { rank: 4, name: 'Three of a Kind', cards: bestHand };
  }
  
  if (countValues[0] === 2 && countValues[1] === 2) {
    return { rank: 3, name: 'Two Pair', cards: bestHand };
  }
  
  if (countValues[0] === 2) {
    return { rank: 2, name: 'One Pair', cards: bestHand };
  }
  
  return { rank: 1, name: 'High Card', cards: bestHand };
}

function getBestFiveCardHand(cards: Card[]): Card[] {
  if (cards.length === 5) return cards;
  
  let bestHand: Card[] = [];
  let bestRank = 0;
  
  // Generate all possible 5-card combinations
  const combinations = getCombinations(cards, 5);
  
  combinations.forEach(combination => {
    const hand = evaluateHand(combination, []);
    if (hand.rank > bestRank) {
      bestRank = hand.rank;
      bestHand = combination;
    }
  });
  
  return bestHand;
}

function getCombinations(array: Card[], size: number): Card[][] {
  if (size > array.length || size <= 0) return [];
  if (size === array.length) return [array];
  if (size === 1) return array.map(item => [item]);
  
  const combinations: Card[][] = [];
  for (let i = 0; i <= array.length - size; i++) {
    const head = array[i];
    const tailCombinations = getCombinations(array.slice(i + 1), size - 1);
    tailCombinations.forEach(tail => combinations.push([head, ...tail]));
  }
  
  return combinations;
}

export function determineWinner(players: Player[], communityCards: Card[]): Player[] {
  const activePlayers = players.filter(p => !p.isFolded);
  
  if (activePlayers.length === 1) {
    return activePlayers;
  }
  
  const playerHands = activePlayers.map(player => ({
    player,
    hand: evaluateHand(player.holeCards, communityCards)
  }));
  
  playerHands.sort((a, b) => b.hand.rank - a.hand.rank);
  
  const bestRank = playerHands[0].hand.rank;
  const winners = playerHands
    .filter(ph => ph.hand.rank === bestRank)
    .map(ph => ph.player);
  
  return winners;
}

export function getAIAction(player: Player, gameState: any): { action: string; amount?: number } {
  const { currentBet, pot, communityCards, phase, players } = gameState;
  const callAmount = currentBet - player.currentBet;
  const activePlayers = players.filter((p: Player) => !p.isFolded);
  
  // Advanced AI logic with multiple factors
  const handStrength = evaluateHand(player.holeCards, communityCards).rank;
  const potOdds = callAmount > 0 ? callAmount / (pot + callAmount) : 0;
  const chipRatio = player.chips / 1000; // Relative to starting chips
  const isLatePosition = activePlayers.indexOf(player) >= activePlayers.length - 2;
  const aggressionFactor = Math.random() * 0.3 + 0.85; // 0.85-1.15 randomness
  
  // Calculate implied odds based on phase
  let phaseMultiplier = 1;
  switch (phase) {
    case 'preflop': phaseMultiplier = 0.8; break;
    case 'flop': phaseMultiplier = 1.0; break;
    case 'turn': phaseMultiplier = 1.2; break;
    case 'river': phaseMultiplier = 1.5; break;
  }
  
  const adjustedHandStrength = handStrength * phaseMultiplier * aggressionFactor;
  
  // Bluffing logic
  const bluffChance = isLatePosition ? 0.15 : 0.08;
  const shouldBluff = Math.random() < bluffChance && phase !== 'preflop';
  
  // Chip stack considerations
  const isShortStack = chipRatio < 0.3;
  const isDeepStack = chipRatio > 1.5;
  
  // Advanced decision making
  if (adjustedHandStrength >= 8 || (shouldBluff && handStrength >= 1)) {
    // Very strong hand or bluff
    if (callAmount === 0) {
      // Slow play sometimes with very strong hands
      if (handStrength >= 9 && Math.random() < 0.3) return { action: 'check' };
      return { action: 'raise', amount: Math.min(currentBet + Math.floor(pot * 0.7), player.chips) };
    }
    
    const raiseAmount = isDeepStack 
      ? Math.min(currentBet * 2.5, player.chips)
      : Math.min(currentBet * 1.8, player.chips);
    return { action: 'raise', amount: Math.floor(raiseAmount) };
    
  } else if (adjustedHandStrength >= 5) {
    // Strong hand
    if (callAmount === 0) return { action: 'check' };
    if (callAmount <= player.chips * 0.15 || isShortStack) return { action: 'call' };
    
    // Raise with good hands in good position
    if (isLatePosition && callAmount <= player.chips * 0.25) {
      return { action: 'raise', amount: Math.min(currentBet * 1.5, player.chips) };
    }
    return { action: 'call' };
    
  } else if (adjustedHandStrength >= 3) {
    // Medium hand
    if (callAmount === 0) return { action: 'check' };
    
    // More conservative with medium hands
    const callThreshold = isShortStack ? 0.15 : (isLatePosition ? 0.12 : 0.08);
    if (callAmount <= player.chips * callThreshold) return { action: 'call' };
    return { action: 'fold' };
    
  } else if (adjustedHandStrength >= 2) {
    // Weak hand
    if (callAmount === 0) {
      // Sometimes bet weak hands as bluff in late position
      if (isLatePosition && Math.random() < 0.1) {
        return { action: 'raise', amount: Math.min(Math.floor(pot * 0.4), player.chips) };
      }
      return { action: 'check' };
    }
    
    // Only call with very good pot odds
    if (potOdds < 0.15 && callAmount <= player.chips * 0.03) return { action: 'call' };
    return { action: 'fold' };
    
  } else {
    // Very weak hand
    if (callAmount === 0) {
      // Occasional bluff in late position
      if (isLatePosition && Math.random() < 0.05) {
        return { action: 'raise', amount: Math.min(Math.floor(pot * 0.3), player.chips) };
      }
      return { action: 'check' };
    }
    return { action: 'fold' };
  }
}