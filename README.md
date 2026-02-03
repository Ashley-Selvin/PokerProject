# PokerProject 🎴

A browser-based poker game built using modern web technologies.  
This project focuses on implementing core poker mechanics with an interactive UI, making it a practical exercise in frontend state management, game logic, and user interaction.

---

## 🧠 Project Overview

**PokerProject** is a web application that simulates a poker game directly in the browser. It handles card dealing, player actions, and game state through frontend logic written in TypeScript, with a lightweight UI rendered via HTML and CSS.

The project was initially prototyped using **Lovable** and is intended as a foundation for future extensions such as improved AI opponents, accurate chip handling, and enhanced game flow.

---

## ✨ Features

- 🃏 Poker deck and card dealing logic  
- 🎮 Interactive browser-based UI  
- 💰 Player chip tracking (basic)  
- ♟️ Turn-based game state handling  
- ⚙️ Modular TypeScript codebase  

*(Some features are intentionally minimal and designed to be extended.)*

---

## 🗂️ Project Structure

PokerProject/
├── public/ # Static assets
├── src/ # Application source code (TypeScript)
│ ├── main.ts # App entry point
│ ├── style.css # Global styles
│ └── game/ # Poker game logic (cards, players, state)
├── index.html # Root HTML file
├── package.json # Project metadata and scripts
├── vite.config.ts # Vite configuration
└── README.md

---

## 🛠️ Tech Stack

- **TypeScript**
- **HTML / CSS**
- **Vite** (development & build tooling)
- **Node.js** (for local development)

---

## 🚀 Getting Started

### Prerequisites

Make sure you have the following installed:

- **Node.js** (v16+ recommended)
- **npm**

Check versions:

```bash
node --version
npm --version

📦 Installation

Clone the repository:

git clone https://github.com/PinkFluffyFis/PokerProject.git
cd PokerProject


Install dependencies:

npm install

▶️ Running the Project

Start the development server:

npm run dev


Vite will start a local server (usually at http://localhost:5173).
Open the URL in your browser to play the game.
