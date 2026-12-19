{
  description = "Expo React Native + Web development environment for BT Radar";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachDefaultSystem (system:
      let
        pkgs = import nixpkgs { inherit system; };
      in {
        devShells.default = pkgs.mkShell {
          name = "bt-radar-expo-dev-shell";
          packages = with pkgs; [
            nodejs
            yarn
            watchman
            git
          ];
        };
      });
}
