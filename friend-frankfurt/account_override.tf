variable "aws_profile" {
  default = "friend-frankfurt"
}

provider "aws" {
  allowed_account_ids = ["235245777870"]
}
