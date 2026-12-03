terraform {
  backend "s3" {
    bucket              = "wireguard-tfstate-235245777870-eu-central-1"
    key                 = "wireguard/frankfurt/terraform.tfstate"
    region              = "eu-central-1"
    profile             = "friend-frankfurt"
    allowed_account_ids = ["235245777870"]
    encrypt             = true
    use_lockfile        = true
  }
}
