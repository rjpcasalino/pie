{
  description = "Flake for building and deploying Raspberry Pi devices and bufflehead";

  inputs = {
    nixpkgs = {
      # unstable
      url = "https://flakehub.com/f/NixOS/nixpkgs/0.1.0.tar.gz";
    };
    determinate = {
      url = "https://flakehub.com/f/DeterminateSystems/determinate/0.1";
    };
    # ThinkPad X13s module from NixOS/nixos-hardware PR #1751 (BrainWart),
    # pinned to the PR head we tested. Switch to plain
    # "github:NixOS/nixos-hardware" once the PR is merged.
    nixos-hardware = {
      url = "github:NixOS/nixos-hardware/9685e1092015b8db4417d5fd79f0865fe20c6cd1";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    forever-toons = {
      url = "git+ssh://forgejo@git.home.arpa/rjpc/forever-toons.git?ref=main";
      flake = false;
    };
    forever-tunes = {
      url = "git+ssh://forgejo@git.home.arpa/rjpc/forever-tunes.git?ref=main";
      flake = false;
    };
  };

  outputs =
    { self
    , determinate
    , nixpkgs
    , nixos-hardware
    , forever-toons
    , forever-tunes
    ,
    }:
    let
      opts = ({ config, pkgs, lib, ... }: {
        options = with lib; with types; {
          hostname = mkOption { type = str; };
          # default is bash
          # FIXME: for some reason I can't set this in common.nix
          shell = mkOption { type = str; };
        };
        config = { };
      });

      piModules = [
        "${nixpkgs}/nixos/modules/installer/sd-card/sd-image-aarch64.nix"
        ./common.nix
      ];
    in
    {
      packages.x86_64-linux.x13s-iso = self.nixosConfigurations.x13s-iso.config.system.build.isoImage;
      packages.aarch64-linux.x13s-iso = self.nixosConfigurations.x13s-iso.config.system.build.isoImage;
      packages.aarch64-linux.bt-sd = self.nixosConfigurations.bt.config.system.build.sdImage;
      packages.aarch64-linux.glance-sd = self.nixosConfigurations.glance.config.system.build.sdImage;

      nixosConfigurations = {
        x13s-iso = nixpkgs.lib.nixosSystem {
          system = "aarch64-linux";
          modules = [
            "${nixpkgs}/nixos/modules/installer/cd-dvd/installation-cd-minimal.nix"
            nixos-hardware.nixosModules.lenovo-thinkpad-x13s
            ./x13s-iso.nix
          ];
        };
        arty = nixpkgs.lib.nixosSystem {
          system = "aarch64-linux";
          modules = [
            nixos-hardware.nixosModules.lenovo-thinkpad-x13s
            ./arty.nix
          ];
        };
        arty-native = nixpkgs.lib.nixosSystem {
          system = "aarch64-linux";
          modules = [
            nixos-hardware.nixosModules.lenovo-thinkpad-x13s
            ./arty.nix
            ({ pkgs, lib, ... }: {
              boot.kernelPackages = lib.mkForce pkgs.linuxPackages_testing;
            })
          ];
        };
        bufflehead = nixpkgs.lib.nixosSystem {
          specialArgs = { inherit forever-toons forever-tunes; };
          modules = [
            ./bufflehead.nix
            ./bt-satellite.nix
            determinate.nixosModules.default
          ];
        };
        zero2w = nixpkgs.lib.nixosSystem {
          modules = piModules ++ [
            opts
            { hostname = "nemo"; shell = "bash"; }
            ./zero2w.nix
          ];
        };
        zeroCool2w = nixpkgs.lib.nixosSystem {
          modules = piModules ++ [
            ./zeroCool2w.nix
            ./bt-satellite.nix
          ];
        };
        pi3Bplus = nixpkgs.lib.nixosSystem {
          modules = piModules ++ [
            opts
            { hostname = "nintendo"; shell = "zsh"; }
            ./pi3Bplus.nix
          ];
        };
        pi4B = nixpkgs.lib.nixosSystem {
          modules = piModules ++ [
            ./pi4B.nix
            ./pi-glances.nix
            ./bt-satellite.nix
          ];
        };
        bt = nixpkgs.lib.nixosSystem {
          system = "aarch64-linux";
          modules = piModules ++ [
            ./bt.nix
            ./pi-glances.nix
          ];
        };
        glance = nixpkgs.lib.nixosSystem {
          system = "aarch64-linux";
          modules = piModules ++ [
            ./glance.nix
            ./pi-glances.nix
            ./bt-satellite.nix
          ];
        };
      };
    };
}
