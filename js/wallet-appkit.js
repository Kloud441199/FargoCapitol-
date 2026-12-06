import { createAppKit } from "https://esm.sh/@reown/appkit@2";
import { EthersAdapter } from "https://esm.sh/@reown/appkit-adapter-ethers@2";
import { SolanaAdapter } from "https://esm.sh/@reown/appkit-adapter-solana@2";
import { BitcoinAdapter } from "https://esm.sh/@reown/appkit-adapter-bitcoin@2";
import { mainnet, bsc, polygon, arbitrum, base, solana, bitcoin } from "https://esm.sh/@reown/appkit@2/networks";

const PROJECT_ID = "6f77fe2fb27f8a46a493975e86a6609e";
let appKit;
let lastAddress = "";

function emitConnected(account) {
  if (!account || !account.address || account.isConnected === false) return;
  const address = String(account.address);
  if (address === lastAddress) return;
  lastAddress = address;
  const caip = String(account.caipAddress || "");
  const chainId = Number(account.chainId || 1);
  let chain = "Ethereum (ERC20)";
  if (caip.startsWith("solana:") || address.length > 40 && !address.startsWith("0x")) chain = "Solana";
  else if (caip.startsWith("bip122:")) chain = "Bitcoin";
  else if (chainId === 56) chain = "BNB Smart Chain (BEP20)";
  else if (chainId === 137) chain = "Polygon";
  else if (chainId === 42161) chain = "Arbitrum";
  else if (chainId === 8453) chain = "Base";
  window.dispatchEvent(new CustomEvent("fargo:wallet-connected", {
    detail: { address, chain, walletId: window.__fargoSelectedWallet || "walletconnect" }
  }));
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
  appKit.subscribeAccount((account) => emitConnected(account));
  window.FargoWalletKit = {
    open: () => appKit.open(),
    ready: true
  };
  window.dispatchEvent(new Event("fargo:wallet-kit-ready"));
} catch (error) {
  console.error("Fargo wallet connection could not initialize:", error);
  window.FargoWalletKit = { ready: false, error: error.message };
  window.dispatchEvent(new Event("fargo:wallet-kit-error"));
}
