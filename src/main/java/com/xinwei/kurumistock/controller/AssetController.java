package com.xinwei.kurumistock.controller;

import com.xinwei.kurumistock.model.UserAsset;
import com.xinwei.kurumistock.service.AssetService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/assets")
@CrossOrigin(origins = "http://localhost:5173")
public class AssetController {

    @Autowired
    private AssetService assetService;

    @GetMapping("/{userId}")
    public UserAsset getAsset(@PathVariable Integer userId) {
        return assetService.getAssetByUserId(userId);
    }

    @PostMapping
    public String addAsset(@RequestBody UserAsset userAsset) {
        assetService.addAsset(userAsset);
        return "Asset added successfully!";
    }

    @PutMapping
    public String updateAsset(@RequestBody UserAsset userAsset) {
        assetService.updateAsset(userAsset);
        return "Asset updated successfully!";
    }

    @DeleteMapping("/{userId}")
    public String deleteAsset(@PathVariable Integer userId) {
        assetService.deleteAssetByUserId(userId);
        return "Asset deleted successfully!";
    }
}