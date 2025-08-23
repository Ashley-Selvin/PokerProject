import type { Config } from "tailwindcss";

/**
 * TailwindCSS Configuration
 *
 * This config extends the default Tailwind theme with:
 * - Custom colors (including poker-specific colors like felt, chips, gold)
 * - Extended border-radius
 * - Keyframe animations for cards and chips
 * - Utility classes for container padding and responsive design
 */

export default {
  // Enable dark mode via class strategy
  darkMode: ["class"],

  // Paths to all template files for purging unused CSS
  content: [
    "./pages/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./app/**/*.{ts,tsx}",
    "./src/**/*.{ts,tsx}"
  ],

  // Optional prefix for all Tailwind classes
  prefix: "",

  theme: {
    // Container defaults
    container: {
      center: true,          // Center container
      padding: "2rem",       // Default container padding
      screens: {
        "2xl": "1400px"      // Max width for 2xl screens
      }
    },

    extend: {
      // Custom colors
      colors: {
        border: "hsl(var(--border))",
        input: "hsl(var(--input))",
        ring: "hsl(var(--ring))",
        background: "hsl(var(--background))",
        foreground: "hsl(var(--foreground))",

        // Primary and secondary colors
        primary: { DEFAULT: "hsl(var(--primary))", foreground: "hsl(var(--primary-foreground))" },
        secondary: { DEFAULT: "hsl(var(--secondary))", foreground: "hsl(var(--secondary-foreground))" },
        destructive: { DEFAULT: "hsl(var(--destructive))", foreground: "hsl(var(--destructive-foreground))" },
        muted: { DEFAULT: "hsl(var(--muted))", foreground: "hsl(var(--muted-foreground))" },
        accent: { DEFAULT: "hsl(var(--accent))", foreground: "hsl(var(--accent-foreground))" },
        popover: { DEFAULT: "hsl(var(--popover))", foreground: "hsl(var(--popover-foreground))" },
        card: { DEFAULT: "hsl(var(--card))", foreground: "hsl(var(--card-foreground))" },

        // Poker-specific colors
        felt: { DEFAULT: "hsl(var(--felt-green))", dark: "hsl(var(--felt-dark))" },
        chip: {
          red: "hsl(var(--chip-red))",
          blue: "hsl(var(--chip-blue))",
          green: "hsl(var(--chip-green))",
          black: "hsl(var(--chip-black))",
          white: "hsl(var(--chip-white))"
        },
        gold: { DEFAULT: "hsl(var(--gold-accent))", dark: "hsl(var(--gold-dark))" },

        // Sidebar specific colors
        sidebar: {
          DEFAULT: "hsl(var(--sidebar-background))",
          foreground: "hsl(var(--sidebar-foreground))",
          primary: "hsl(var(--sidebar-primary))",
          "primary-foreground": "hsl(var(--sidebar-primary-foreground))",
          accent: "hsl(var(--sidebar-accent))",
          "accent-foreground": "hsl(var(--sidebar-accent-foreground))",
          border: "hsl(var(--sidebar-border))",
          ring: "hsl(var(--sidebar-ring))"
        }
      },

      // Border radius extension
      borderRadius: {
        lg: "var(--radius)",
        md: "calc(var(--radius) - 2px)",
        sm: "calc(var(--radius) - 4px)"
      },

      // Custom keyframe animations
      keyframes: {
        "accordion-down": {
          from: { height: "0" },
          to: { height: "var(--radix-accordion-content-height)" }
        },
        "accordion-up": {
          from: { height: "var(--radix-accordion-content-height)" },
          to: { height: "0" }
        },
        "deal-card": {
          "0%": { transform: "translateX(-100px) translateY(-100px) scale(0)", opacity: "0" },
          "50%": { opacity: "1" },
          "100%": { transform: "translateX(0) translateY(0) scale(1)", opacity: "1" }
        },
        "chip-stack": {
          "0%": { transform: "translateY(10px) scale(0.8)", opacity: "0" },
          "100%": { transform: "translateY(0) scale(1)", opacity: "1" }
        },
        "pulse-gold": {
          "0%, 100%": { boxShadow: "0 0 0 0 hsl(var(--gold-accent) / 0.7)" },
          "50%": { boxShadow: "0 0 0 10px hsl(var(--gold-accent) / 0)" }
        }
      },

      // Named animations
      animation: {
        "accordion-down": "accordion-down 0.2s ease-out",
        "accordion-up": "accordion-up 0.2s ease-out",
        "deal-card": "deal-card 0.6s ease-out",
        "chip-stack": "chip-stack 0.4s ease-out",
        "pulse-gold": "pulse-gold 2s infinite"
      },

      // Custom background gradients
      backgroundImage: {
        "gradient-felt": "var(--gradient-felt)",
        "gradient-gold": "var(--gradient-gold)",
        "gradient-dark": "var(--gradient-dark)"
      },

      // Custom shadows
      boxShadow: {
        card: "var(--shadow-card)",
        chip: "var(--shadow-chip)",
        elegant: "var(--shadow-elegant)"
      }
    }
  },

  // Plugins
  plugins: [require("tailwindcss-animate")]
} satisfies Config;
