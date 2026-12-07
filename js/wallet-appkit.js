import Onboard from "https://esm.sh/@web3-onboard/core@2";
import injectedModule from "https://esm.sh/@web3-onboard/injected-wallets@2";
import walletConnectModule from "https://esm.sh/@web3-onboard/walletconnect@2";

const PROJECT_ID = "6f77fe2fb27f8a46a493975e86a6609e";
const CHAIN_INFO = {
  1: { name: "Ethereum", label: "Ethereum (ERC20)" },
  56: { name: "BNB Smart Chain", label: "BNB Smart Chain (BEP20)" },
  137: { name: "Polygon", label: "Polygon" },
  42161: { name: "Arbitrum", label: "Arbitrum" },
  8453: { name: "Base", label: "Base" }
};

let onboard;
let lastAccountKey = "";
let lastAccount = null;
let modalOpen = false;

function normalizeChainId(value) {
  if (typeof value === "number") return value;
  if (typeof value !== "string") return 1;
  if (value.startsWith("0x")) return parseInt(value, 16);
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 1;
}

function walletDetails(wallet) {
  const account = wallet && Array.isArray(wallet.accounts) ? wallet.accounts[0] : null;
  if (!account || !account.address) return null;
  const address = String(account.address).trim();
  const chainId = normalizeChainId(wallet.chains && wallet.chains[0] && wallet.chains[0].id);
  const chainInfo = CHAIN_INFO[chainId] || { name: "EVM network", label: "EVM · Chain " + chainId };
  const walletName = String(wallet.label || "WalletConnect");
  return {
    address,
    chain: chainInfo.label,
    chainId,
    walletName,
    walletId: walletName.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "wallet",
  };
}

function emitWalletState(wallets) {
  const wallet = Array.isArray(wallets) ? wallets[0] : null;
  const details = walletDetails(wallet);
  if (!details) {
    if (lastAccountKey) {
      const disconnected = lastAccount;
      lastAccountKey = "";
      lastAccount = null;
      window.dispatchEvent(new CustomEvent("fargo:wallet-disconnected", { detail: disconnected }));
    }
    window.dispatchEvent(new CustomEvent("fargo:wallet-state", {
      detail: { status: modalOpen ? "connecting" : "idle" }
    }));
    return;
  }

  const key = details.address.toLowerCase() + "|" + details.chainId + "|" + details.walletId;
  lastAccount = details;
  if (key !== lastAccountKey) {
    lastAccountKey = key;
    window.dispatchEvent(new CustomEvent("fargo:wallet-connected", { detail: details }));
  }
  window.dispatchEvent(new CustomEvent("fargo:wallet-state", {
    detail: { status: "connected", account: details }
  }));
}

function syncWallets() {
  try {
    if (onboard) emitWalletState(onboard.state.get().wallets);
  } catch (error) {
    console.warn("[Fargo Wallet] Could not read connected wallet state:", error);
  }
}

try {
  const injected = injectedModule();
  const walletConnect = walletConnectModule({
    projectId: PROJECT_ID,
    dappUrl: window.location.origin,
    requiredChains: [1],
    optionalChains: [56, 137, 42161, 8453]
  });

  onboard = Onboard({
    wallets: [injected, walletConnect],
    chains: [
      { id: "0x1", token: "ETH", label: "Ethereum", rpcUrl: "https://cloudflare-eth.com" },
      { id: "0x38", token: "BNB", label: "BNB Smart Chain", rpcUrl: "https://bsc-dataseed.binance.org" },
      { id: "0x89", token: "POL", label: "Polygon", rpcUrl: "https://polygon-rpc.com" },
      { id: "0xa4b1", token: "ETH", label: "Arbitrum One", rpcUrl: "https://arb1.arbitrum.io/rpc" },
      { id: "0x2105", token: "ETH", label: "Base", rpcUrl: "https://mainnet.base.org" }
    ],
    appMetadata: {
      name: "Fargo Capitol",
      icon: window.location.origin + "/wsc-logo.png",
      description: "Connect a supported EVM wallet to Fargo Capitol.",
      explore: window.location.origin,
      recommendedInjectedWallets: [
        { name: "MetaMask", url: "https://metamask.io" },
        { name: "Trust Wallet", url: "https://trustwallet.com" },
        { name: "Coinbase Wallet", url: "https://wallet.coinbase.com" },
        { name: "Binance Web3 Wallet", url: "https://www.binance.com/en/web3wallet" },
        { name: "OKX Wallet", url: "https://www.okx.com/web3" }
      ]
    },
    connect: {
      autoConnectLastWallet: true,
      showSidebar: false,
      removeWhereIsMyWalletWarning: true
    },
    accountCenter: {
      desktop: { enabled: true, position: "topRight", minimal: true },
      mobile: { enabled: true, position: "topRight", minimal: true }
    },
    theme: {
      "--w3o-background-color": "#101a25",
      "--w3o-foreground-color": "#172535",
      "--w3o-text-color": "#f4f7fb",
      "--w3o-border-color": "#2b3c4e",
      "--w3o-action-color": "#10b981",
      "--w3o-border-radius": "14px"
    },
    disableFontDownload: true
  });

  onboard.state.select("wallets").subscribe((wallets) => emitWalletState(wallets));
  syncWallets();

  window.FargoWalletKit = {
    open: async () => {
      modalOpen = true;
      window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "connecting" } }));
      try {
        const wallets = await onboard.connectWallet();
        modalOpen = false;
        emitWalletState(wallets);
        if (!wallets || !wallets.length) {
          window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "idle" } }));
        }
        return wallets;
      } catch (error) {
        modalOpen = false;
        window.dispatchEvent(new CustomEvent("fargo:wallet-state", { detail: { status: "idle" } }));
        console.error("[Fargo Wallet] Connection failed:", error);
        throw error;
      }
    },
    disconnect: async () => {
      const primary = onboard.state.get().wallets[0];
      if (primary) await onboard.disconnectWallet({ label: primary.label });
      syncWallets();
    },
    getAccount: () => {
      syncWallets();
      return lastAccount;
    },
    ready: true
  };

  window.addEventListener("focus", syncWallets);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncWallets();
  });
  window.dispatchEvent(new Event("fargo:wallet-kit-ready"));
} catch (error) {
  console.error("[Fargo Wallet] Wallet interface could not initialize:", error);
  window.FargoWalletKit = { ready: false, error: error.message };
  window.dispatchEvent(new Event("fargo:wallet-kit-error"));
}
