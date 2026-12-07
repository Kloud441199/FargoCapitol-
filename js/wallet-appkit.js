import { createAppKit } from "https://esm.sh/@reown/appkit@2";
import { EthersAdapter } from "https://esm.sh/@reown/appkit-adapter-ethers@2";
import { SolanaAdapter } from "https://esm.sh/@reown/appkit-adapter-solana@2";
import { BitcoinAdapter } from "https://esm.sh/@reown/appkit-adapter-bitcoin@2";
import { mainnet, bsc, polygon, arbitrum, base, solana, bitcoin } from "https://esm.sh/@reown/appkit@2/networks";

const PROJECT_ID = "6f77fe2fb27f8a46a493975e86a6609e";
let appKit;
let lastAccountKey = "";
let lastAccount = null;
let modalOpen = false;

function accountDetails(account) {
  if (!account || !account.address || account.isConnected === false) return null;
  const address = String(account.address);
  const caip = String(account.caipAddress || "");
  const chainId = Number(account.chainId || 1);
  let chain = "Ethereum (ERC20)";
  if (caip.startsWith("solana:") || (address.length > 40 && !address.startsWith("0x"))) chain = "Solana";
  else if (caip.startsWith("bip122:")) chain = "Bitcoin";
  else if (chainId === 56) chain = "BNB Smart Chain (BEP20)";
  else if (chainId === 137) chain = "Polygon";
  else if (chainId === 42161) chain = "Arbitrum";
  else if (chainId === 8453) chain = "Base";
  const walletInfo = account.walletInfo || account.wallet || {};
  const walletName = String(walletInfo.name || walletInfo.walletName || window.__fargoSelectedWallet || "WalletConnect");
  return {
    address,
    chain,
    walletId: walletName.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "walletconnect",
    walletName,
    caipAddress: caip
  };
}

function emitAccount(account) {
  const details = accountDetails(account);
  if (!details) {
    if (lastAccountKey) {
      const disconnectedAccount = lastAccount;
      lastAccountKey = "";
      lastAccount = null;
      window.dispatchEvent(new CustomEvent("fargo:wallet-disconnected", { detail: disconnectedAccount }));
      window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "disconnected", account: disconnectedAccount } }));
    }
    return;
  }

  const key = details.address.toLowerCase() + "|" + details.chain;
  lastAccount = details;
  if (key === lastAccountKey) {
    window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "connected", account: details } }));
    return;
  }
  lastAccountKey = key;

  // Close the Reown overlay as soon as its account store confirms the connection.
  try { if (appKit && typeof appKit.close === "function") appKit.close(); } catch (error) {
    console.warn("[Fargo Wallet] Could not close Reown modal after connection:", error);
  }
  modalOpen = false;
  window.dispatchEvent(new CustomEvent("fargo:wallet-connected", { detail: details }));
  window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "connected", account: details } }));
}

function syncAccount() {
  try {
    if (!appKit || typeof appKit.getAccount !== "function") return;
    emitAccount(appKit.getAccount());
  } catch (error) {
    console.warn("[Fargo Wallet] Could not read current Reown account:", error);
  }
}

try {
  const metadata = {
    name: "Fargo Capitol",
    description: "Connect your crypto wallet to Fargo Capitol",
    url: window.location.origin,
    icons: [window.location.origin + "/wsc-logo.png"]
  };
  appKit = createAppKit({
    adapters: [new EthersAdapter(), new SolanaAdapter(), new BitcoinAdapter({ projectId: PROJECT_ID })],
    networks: [mainnet, bsc, polygon, arbitrum, base, solana, bitcoin],
    projectId: PROJECT_ID,
    metadata,
    features: { analytics: false, email: false, socials: [] },
    themeMode: "dark",
    themeVariables: {
      "--w3m-accent": "#18b981",
      "--w3m-border-radius-master": "12px"
    }
  });

  appKit.subscribeAccount((account) => emitAccount(account));
  if (typeof appKit.subscribeState === "function") {
    appKit.subscribeState((state) => {
      const isOpen = !!(state && state.open);
      if (modalOpen && !isOpen && !lastAccountKey) {
        window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "idle" } }));
      }
      modalOpen = isOpen;
    });
  }

  window.FargoWalletKit = {
    open: () => {
      modalOpen = true;
      window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "connecting" } }));
      try {
        return Promise.resolve(appKit.open()).catch((error) => {
          modalOpen = false;
          window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "idle" } }));
          console.error("[Fargo Wallet] Reown could not open:", error);
          throw error;
        });
      } catch (error) {
        modalOpen = false;
        window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "idle" } }));
        throw error;
      }
    },
    getAccount: () => {
      syncAccount();
      return lastAccount;
    },
    ready: true
  };

  // Reconcile sessions restored after returning from a wallet app or refreshing the page.
  syncAccount();
  window.addEventListener("focus", syncAccount);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncAccount();
  });
  window.dispatchEvent(new Event("fargo:wallet-kit-ready"));
} catch (error) {
  console.error("Fargo wallet connection could not initialize:", error);
  window.FargoWalletKit = { ready: false, error: error.message };
  window.dispatchEvent(new Event("fargo:wallet-kit-error"));
}
